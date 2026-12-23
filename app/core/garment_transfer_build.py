"""The garment transfer in the Build (plan ``docs/superpowers/plans/2026-12-20-garment-transfer.md``, stage 2): before
``garment_template._build_drape`` drapes a piece it asks here whether another character of the world already has a REAL
drape of the same cut on a body of the same topology. If so that drape is carried over (``garment_transfer``), measured
in every pose the drape itself measures, judged (``garment_transfer.judge_transfer``) and, only when every gate passes,
stored as this character's drape. In every other case the answer is None and the ordinary drape runs; one log line says
why. Nothing here raises into a Build.

When a piece may be transferred (``target_reason``): a kind of ``garment_transfer_bundle.SOURCE_KINDS`` that is really
draped (today the skirt alone), nothing under it that keys its drape (``garment_template.under_tokens``
empty: no lower layer, no boot, no attached part, no chest shaping), a base body that carries template vertices, and no
real drape asked for (``declined``).

Which drape may be the source (``source_record``): an accepted drape that is no transfer itself, with the same
``source_key`` — the piece's own cache key with the body taken out — whose own ``tsig`` is exactly the key of its parameters
on its own body with nothing under it, on a body of the same template topology, with its bundle beside it made from
the very GLB on disk (``glb_sha256``). It must be current on its own character (``garment_template.cut_behind``: a drape of
an old cut would hand the old pattern on, to a piece that then never becomes due) and show no skin in any pose itself:
its poke comes along.

``decline`` ("Drape on this body") asks for a real drape once, for the piece as it is now. When that drape fails, for
whatever reason, ``keep_transfer`` takes the request back and notes the failure (``transfer.real_drape_failed``): the
carried drape goes on being worn, and nothing is due that would fail again by itself.

The index (``world_kv`` key ``INDEX_KEY``): ``{item_id: [{character, tsig, key, topology_id, at}]}``, one entry per
character and key, newest first. Only ``note_source`` writes it, called by ``_build_drape`` after a real drape; it is a list
of places to look, never proof: every entry is checked against the files, and an entry whose files are gone (a deleted
or renamed character) is skipped and dropped by the next write. Read through ``read_scope.memo``, so a poll that asks
for many pieces reads one row and lists no folder.

The texture from cut: a piece whose ``texture`` is "cut" shows an atlas laid out for the SOURCE's cut, so the transfer
takes the source's islands, its cut record and atlas (and the back view the atlas was made with) along, under the same
``csig`` — or does not happen (``cut_plan``). No image job is spent for such a piece
(``garment_cut_texture.build_state`` reads ``transferred_cut_ready``).
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np

from app.core import read_scope
from app.core.log import get_logger

logger = get_logger(__name__)

INDEX_KEY = "garment_transfer_sources"
#: Sources tried for one skirt. A try costs one to two seconds until its geometry is judged and six to twelve more for the
#: pose shapes and the posed measure (2026-12-23), against 53-63 s of a mini skirt's drape and about twice that of a midi's:
#: three refused tries stay below two thirds of one.
MAX_TRIES = 3
#: Sources whose bodies are compared for the order of the tries (a bundle is read for each, about 0.05 s).
MAX_RANKED = 12
#: The seconds the plan names for a transfer (measured 2026-12-23: a mini skirt 8-10 s, a midi 12-14 s).
ESTIMATE_S = 10
#: The posed measure takes 3-8 s; past this the machine is not answering and the drape is the better use of the time.
MEASURE_TIMEOUT_S = 120
#: Entries kept per item (one per character and key).
MAX_ENTRIES = 60


# --- the index -------------------------------------------------------------------------------------------------------

def _load_index() -> Dict[str, List[Dict[str, Any]]]:
    """The stored index; raises when the database cannot be read (``note_source`` then writes nothing). A value that is
    no JSON object holds nothing worth keeping and reads as empty."""
    from app.core.db import get_connection
    row = get_connection().execute("SELECT value FROM world_kv WHERE key=?", (INDEX_KEY,)).fetchone()
    try:
        data = json.loads(row[0]) if row and row[0] else {}
    except ValueError:
        logger.warning("Transfer index unreadable, started anew")
        data = {}
    return data if isinstance(data, dict) else {}


def _read_index() -> Dict[str, List[Dict[str, Any]]]:
    try:
        return _load_index()
    except Exception as exc:  # noqa: BLE001 — no index is no source, never a failed Build
        logger.debug("Transfer index not read: %s", exc)
        return {}


def index_entries(item_id: str) -> List[Dict[str, Any]]:
    """The index entries of an item, newest first."""
    entries = read_scope.memo(INDEX_KEY, "", _read_index).get(item_id)
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def source_key(params: Mapping[str, Any], texture_sha: Any) -> str:
    """The drape's key without its body: ``garment_template.tsig`` with no base and nothing under the piece, plus where
    the texture comes from (``tsig`` leaves that out)."""
    from app.core import garment_template as gt
    return f"{gt.tsig(dict(params), base_sha='', texture_sha=texture_sha, lower=[])}:{params.get('texture') or ''}"


def note_source(character_name: str, record: Mapping[str, Any], topology_id: str) -> None:
    """Remember a real drape that has a bundle as a source (called by ``_build_drape`` only)."""
    from app.core import garment_template as gt
    from app.core.db import transaction
    from app.core.keyed_lock import keyed_lock
    item_id = str(record["item_id"])
    entry = {"character": character_name, "tsig": str(record["tsig"]), "topology_id": str(topology_id),
             "key": source_key(record["params"], record.get("texture_sha")), "at": str(record.get("created_at") or "")}
    with keyed_lock(INDEX_KEY, ""):
        index = _load_index()
        old = index.get(item_id) if isinstance(index.get(item_id), list) else []
        kept = [e for e in old if isinstance(e, dict)
                and (e.get("character"), e.get("key")) != (entry["character"], entry["key"])
                and gt.drape_path(str(e.get("character") or ""), item_id, str(e.get("tsig") or "")).is_file()]
        index[item_id] = [entry, *kept][:MAX_ENTRIES]
        with transaction() as conn:
            conn.execute("INSERT INTO world_kv (key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (INDEX_KEY, json.dumps(index)))
    read_scope.clear()


# --- who may give, who may take --------------------------------------------------------------------------------------

def target_reason(character_name: str, item_id: str, *, params: Mapping[str, Any], under: List[str],
                  topology_id: str) -> str:
    """Why this piece is draped for real whatever sources exist ("" = a transfer may be tried)."""
    from app.core import garment_template as gt
    from app.core.garment_transfer_bundle import SOURCE_KINDS
    params = dict(params)
    if params.get("kind") not in SOURCE_KINDS or gt.build_kind(params) != params.get("kind"):
        return "kind"
    if gt.corset_top(params):
        return "corset shell"
    if under:
        return "something under the piece keys its drape"
    if not topology_id:
        return "the body carries no template vertices"
    if declined(character_name, item_id):
        return "a real drape was asked for"
    return ""


def source_record(entry: Mapping[str, Any], item_id: str, key: str, topology_id: str) -> Optional[Dict[str, Any]]:
    """The drape record behind an index entry when it may be the source of a piece with ``key``, else None (module
    docstring). Reads one small JSON; the GLB itself is checked when it is used (``load_source``)."""
    from app.core import garment_template as gt
    from app.core.garment_store import read_record
    from app.core.garment_transfer import TRANSFER_LIMITS
    from app.core.garment_transfer_bundle import SOURCE_KINDS
    if entry.get("key") != key or entry.get("topology_id") != topology_id:
        return None
    who, sig = str(entry.get("character") or ""), str(entry.get("tsig") or "")
    if not who or not sig:
        return None
    path = gt.drape_path(who, item_id, sig)
    rec = read_record(path.with_suffix(".json"))
    if rec.get("accepted") is not True or rec.get("item_id") != item_id or rec.get("tsig") != sig:
        return None
    if rec.get("transfer") or rec.get("shaping") or rec.get("inner_collider") or rec.get("colliders"):
        return None
    params = rec.get("params") or {}
    if params.get("kind") not in SOURCE_KINDS:        # an entry or a bundle from when the kind was one
        return None
    if source_key(params, rec.get("texture_sha")) != key:
        return None
    # nothing under it: with an empty token list the record's own key comes out exactly
    if gt.tsig(params, base_sha=str(rec.get("base_model_sha256") or ""), texture_sha=rec.get("texture_sha"),
               lower=[]) != sig:
        return None
    if not path.is_file() or not gt.transfer_path(who, item_id, sig).is_file():
        return None
    # skin that shows through the source shows through the transfer too: no try is spent on it
    for pose in ((rec.get("metrics") or {}).get("draped") or {}).values():
        if float((pose or {}).get("poke_share") or 0.0) >= TRANSFER_LIMITS["poke_share"]:
            return None
    if gt.cut_behind(who, item_id, rec, params, base_sha=str(rec.get("base_model_sha256") or ""),
                     lower=list(rec.get("lower") or [])):
        return None
    return rec


def candidates(character_name: str, item_id: str, *, params: Mapping[str, Any], texture_sha: Any, under: List[str],
               topology_id: str) -> List[Tuple[str, Dict[str, Any]]]:
    """``[(character, drape record)]`` that may be carried over to this piece, newest first; [] when it is draped for real
    anyway. Cheap enough for a poll: the index row and one record per match."""
    key = source_key(params, texture_sha)
    entries = [e for e in index_entries(item_id) if e.get("key") == key]
    if not entries or target_reason(character_name, item_id, params=params, under=under, topology_id=topology_id):
        return []
    out = []
    for entry in entries:
        who = str(entry.get("character") or "")
        if who == character_name:
            continue
        rec = source_record(entry, item_id, key, topology_id)
        if rec is not None and cut_plan(who, character_name, item_id, rec) is not None:
            out.append((who, rec))
    return out


def planned_source(character_name: str, item_id: str, *, base_sha: str, lower: List[str],
                   item: Optional[Dict[str, Any]] = None) -> str:
    """The character whose drape the next Build would try first for this piece ("" = none): the plan's label. Never
    raises."""
    from app.core import garment_template as gt
    from app.core import garment_transfer_bundle as gtb
    try:
        if item is None:
            from app.models.inventory import get_item
            item = get_item(item_id)
        if not index_entries(item_id):
            return ""
        sig, _reason, sources, params, under = gt._key(character_name, item_id, base_sha=base_sha, lower=lower, item=item)
        if sig is None or not params:
            return ""
        topology = gtb.template_ids(gt.base_meta_for(character_name, base_sha))[1]
        found = candidates(character_name, item_id, params=params, texture_sha=gt.texture_sha_of(sources), under=under,
                           topology_id=topology)
        return found[0][0] if found else ""
    except Exception as exc:  # noqa: BLE001 — a plan never fails on it
        logger.debug("Transfer of %s for %s not planned: %s", item_id, character_name, exc)
        return ""


# --- "drape it for real" --------------------------------------------------------------------------------------------

def declined(character_name: str, item_id: str) -> bool:
    """Whether the user asked for a real drape of the piece on this character (``decline``)."""
    from app.core import garment_template as gt
    from app.core.garment_store import read_record
    return any((read_record(p).get("transfer") or {}).get("declined") for p in gt.drape_metas(character_name, item_id))


class PieceBusy(RuntimeError):
    """The piece is being built now (``garment_template.build_lock``): the route answers 409 with this text."""


def decline(character_name: str, item_id: str) -> int:
    """Mark the piece's transferred drapes as not wanted -> how many; ``PieceBusy`` while the piece is being built. ``garment_template.drape_state`` then calls the
    piece not draped, and the next Build drapes it for real (the record is replaced by the drape's; until then the
    figure shown stays)."""
    from app.core import figure
    from app.core import garment_template as gt
    from app.core.garment_store import read_record, write_record
    lock = gt.build_lock(character_name, item_id)
    if not lock.acquire(blocking=False):
        raise PieceBusy("This piece is being built now — try again when it is done")
    try:
        n = 0
        for path in gt.drape_metas(character_name, item_id):
            rec = read_record(path)
            if rec.get("transfer") and not rec["transfer"].get("declined"):
                block = {k: v for k, v in rec["transfer"].items() if k != "real_drape_failed"}
                write_record(path, {**rec, "transfer": {**block, "declined": True}})
                n += 1
    finally:
        lock.release()
    if n:
        read_scope.clear()
        figure.invalidate()
    return n


def keep_transfer(character_name: str, item_id: str, error: str, outcome: str = "") -> int:
    """The real drape ``decline`` asked for did not come (refused by its checks, a timeout, no Blender, an error): the
    transferred drapes serve again, each with ``real_drape_failed`` ``{error, outcome, at}`` for the Figure row -> how many
    (0: none was declined, the failure is an ordinary one). Never raises."""
    from app.core import figure
    from app.core import garment_template as gt
    from app.core.garment_store import read_record, write_record
    from app.core.timeutils import utc_now_iso
    n = 0
    try:
        for path in gt.drape_metas(character_name, item_id):
            rec = read_record(path)
            if not (rec.get("transfer") or {}).get("declined"):
                continue
            block = {k: v for k, v in rec["transfer"].items() if k != "declined"}
            block["real_drape_failed"] = {"error": str(error or "?"), "outcome": str(outcome or ""), "at": utc_now_iso()}
            write_record(path, {**rec, "transfer": block})
            n += 1
        if n:
            logger.warning("The real drape of %s for %s failed (%s) — the drape carried over from another character stays",
                           item_id, character_name, error)
            read_scope.clear()
            figure.invalidate()
    except Exception as exc:  # noqa: BLE001 — reporting a failure never adds one
        logger.warning("Transferred drape of %s for %s not restored: %s", item_id, character_name, exc)
    return n


def drop_declined(character_name: str, item_id: str, keep: Path) -> None:
    """After a REAL drape: the piece's declined transfers have done their work — their files go (``keep`` = the record
    just written), so a later change of the piece may be transferred again."""
    from app.core import garment_template as gt
    from app.core.garment_store import read_record
    for path in gt.drape_metas(character_name, item_id):
        if path == keep or not (read_record(path).get("transfer") or {}).get("declined"):
            continue
        for old in (path.with_suffix(".glb"), gt.islands_path(character_name, item_id, path.stem[len(item_id) + 1:]), path):
            old.unlink(missing_ok=True)


# --- the texture from cut --------------------------------------------------------------------------------------------

def cut_plan(source: str, target: str, item_id: str, rec: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """What the texture from cut needs carried along: {} for a piece that is not textured from the cut,
    ``{csig, back_view}`` when the source's atlas fits the target as it is, None when it does not — the source has no
    ready atlas for its own islands, or the target has a back view of its own that the atlas was not made with, or a
    placket is painted onto the atlas at every assembly along the lines of the TARGET's own cut
    (``garment_cut_texture.placket_atlas``), which are not those of the source's islands. Such a piece is draped for
    real: its islands would be the source's and no atlas of the target's cut could be put on them."""
    from app.core import garment_cut_texture as gct
    from app.core import garment_template as gt
    params = rec.get("params") or {}
    if params.get("texture") != "cut":
        return {}
    if gct.placket_of(item_id)[0] != "none":
        return None
    info = gt.cut_info(source, item_id, dict(rec))
    if info["cut_state"] != "ready" or not info.get("csig"):
        return None
    mine, theirs = gct.back_view(target, item_id), gct.back_view(source, item_id)
    if mine is not None and gct.back_sha(target, item_id) != gct.back_sha(source, item_id):
        return None
    return {"csig": info["csig"], "back_view": str(theirs) if theirs is not None and mine is None else ""}


def _copy(src: Path, dst: Path) -> None:
    """``src`` to ``dst`` in one step (a temp file beside it, then replace): a reader never sees half a picture."""
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def copy_cut(source: str, target: str, item_id: str, plan: Mapping[str, Any]) -> None:
    """The source's cut record, atlas and stored answers under the same ``csig`` in the target's store, and the back view
    they were made with when the target has none (without it the same islands would ask for another ``csig``)."""
    from app.core import garment_cut_texture as gct
    from app.core import garment_template_views as tv
    folder = gct.cut_dir(target)
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{item_id}_{plan['csig']}"
    files = [p for p in gct.cut_dir(source).iterdir() if p.is_file() and p.name.startswith(stem + ".")]
    # the record last: a reader that finds it finds its atlas
    for path in sorted(files, key=lambda p: p.name == stem + ".json"):
        _copy(path, folder / path.name)
    if plan.get("back_view"):
        dst = tv.view_path(target, item_id, "back")
        dst.parent.mkdir(parents=True, exist_ok=True)
        src = Path(plan["back_view"])
        _copy(src, dst)
        _copy(src.with_suffix(".json"), dst.with_suffix(".json"))
    read_scope.clear()


def carried_texture_from(character_name: str, item_id: str, drape: Mapping[str, Any]) -> str:
    """The character the piece's cut texture came from together with its ``drape`` (``garment_cut_texture.current_drape``),
    "" for a piece with a cut of its own. While it is not "" no image job may start for the piece: an atlas made for this
    body's cut does not fit the carried drape and would be shown nowhere."""
    from app.core import garment_template as gt
    from app.models.inventory import get_item
    block = (drape.get("record") or {}).get("transfer") or {}
    if drape.get("state") != "ready" or not block or (gt.params_of(get_item(item_id)) or {}).get("texture") != "cut":
        return ""
    return str(block.get("from_character") or "")


def transferred_cut_ready(character_name: str, item_id: str, *, item: Optional[Dict[str, Any]] = None,
                          profile: Optional[Dict[str, Any]] = None) -> bool:
    """Whether the piece's current drape is a transfer, so its carried atlas is in use (``drape_state`` calls it not
    draped as soon as the atlas no longer fits): the Build then owes it no texture
    (``garment_cut_texture.build_state`` — its own plan is made for the cut of THIS body, which the drape does not
    have)."""
    from app.core import base_body, figure
    from app.core import garment_template as gt
    base = base_body.current_base(character_name, profile=profile)
    if not base:
        return False
    lower = gt.lower_layers(figure.worn_sets(character_name, profile=profile).own, item_id)
    state = gt.drape_state(character_name, item_id, base_sha=base[1], lower=lower, item=item)
    return bool(state["state"] == "ready" and (state["record"] or {}).get("transfer"))


# --- the transfer itself --------------------------------------------------------------------------------------------

def smooth_normals(V: np.ndarray, F: np.ndarray) -> np.ndarray:
    """Vertex normals weighted by the corner angles (Blender's smooth shading, what a drape's export carries)."""
    a = [V[F[:, k]] for k in range(3)]
    n = np.cross(a[1] - a[0], a[2] - a[0])
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-20)[:, None]
    out = np.zeros_like(V)
    for k in range(3):
        u, v = a[(k + 1) % 3] - a[k], a[(k + 2) % 3] - a[k]
        c = (u * v).sum(1) / np.maximum(np.linalg.norm(u, axis=1) * np.linalg.norm(v, axis=1), 1e-20)
        w = np.arccos(np.clip(c, -1.0, 1.0))
        for i in range(3):
            out[:, i] += np.bincount(F[:, k], weights=w * n[:, i], minlength=len(V))
    size = np.linalg.norm(out, axis=1)
    return np.where(size[:, None] > 1e-12, out / np.maximum(size, 1e-12)[:, None], [0.0, 1.0, 0.0])


def load_source(who: str, item_id: str, rec: Mapping[str, Any]) -> Tuple[bytes, Dict[str, np.ndarray]]:
    """The source drape's GLB and its bundle; ValueError when the bundle was made from another GLB or by another
    version."""
    from app.core import garment_template as gt
    from app.core import garment_transfer_bundle as gtb
    raw = gt.drape_path(who, item_id, rec["tsig"]).read_bytes()
    bundle = gtb.load(gt.transfer_path(who, item_id, rec["tsig"]))
    if str(bundle.get("glb_sha256")) != hashlib.sha256(raw).hexdigest():
        raise ValueError("the bundle was made from another drape GLB")
    return raw, bundle


def body_distance(a: np.ndarray, b: np.ndarray) -> float:
    """How different two bodies are built (template order): RMS distance of their vertices after each is set on its
    centre and scaled to its height. The nearest body is tried first."""
    ok = np.isfinite(a).all(1) & np.isfinite(b).all(1)
    if not ok.any():
        return float("inf")

    def norm(V):
        V = V[ok]
        return (V - V.mean(0)) / max(float(np.ptp(V[:, 1])), 1e-6)
    return float(np.sqrt(((norm(a) - norm(b)) ** 2).sum(1).mean()))


def carry(raw: bytes, bundle: Mapping[str, Any], *, body_glb: bytes, topology_id: str, kind: str,
          groups: List[Dict[str, Any]], poses, gate_pose: str, name: str, scratch: Path,
          influence: Mapping[str, Mapping[str, float]]) -> Dict[str, Any]:
    """One transfer, judged: ``{ok, rows, metrics, glb, pose_shapes, anchor_sig, error}``. The geometry is judged first;
    only a piece that passes there is measured in Blender. ``influence`` = per pose the source's shape influences
    (its record's ``draped[pose]["shapes"]``)."""
    from app.core import garment_transfer as gtr
    from app.core import garment_transfer_bundle as gtb
    from app.core import glb_mesh
    garment = glb_mesh.garment_arrays(raw)
    tv = gtb.body_vertices(body_glb, str(bundle["template_id"]))
    if tv is None:
        raise ValueError("the target body carries no template vertices")
    V_tpl, tpl_to_glb = tv
    anchor = gtb.anchor(bundle)
    V, m = gtb.transfer(bundle, anchor, V_tpl, topology_id)
    m["squash"] = gtb.squash(bundle, anchor, garment, V)
    out: Dict[str, Any] = {"ok": False, "metrics": {"transfer": m}, "error": "", "outcome": "", "glb": None, "pose_shapes": None,
                           "anchor_sig": anchor_sig(bundle)}
    out["rows"] = [r for r in gtr.judge_transfer(m, kind) if not r["check"].startswith("poke_share")]
    if not gtr.transfer_passed(out["rows"]):
        return out
    target_skin = gtb.body_skin(body_glb, tpl_to_glb)
    J, Wt, names, winfo = gtr.transfer_weights(
        anchor, gtb.template_faces(str(bundle["template_id"])), garment.joints, garment.weights, garment.joint_names,
        gtb.bundle_skin(bundle), target_skin, rows=np.asarray(bundle["inv"], np.int64),
        parents=garment.joint_parents)
    m["weights"] = winfo
    shapes = gtb.pose_deltas(bundle, anchor, garment, V_tpl)
    if shapes:
        shapes, m["pose_push_mm"] = gtb.clear_poses(bundle, anchor, V, skin=(J, Wt, names), shapes=shapes, body_glb=body_glb,
                                                    body=target_skin, dst_V_tpl=V_tpl, influence=influence,
                                                    own_skin=(garment.joints, garment.weights, garment.joint_names))
    res = gtb.measure(body_glb, raw, V, rim_positions=gtb.row_positions(bundle, V, "rim"),
                      hem_positions=[gtb.row_positions(bundle, V, k) for k in ("hem", "hem_up")], poses=poses,
                      design_pose=gate_pose, out_dir=scratch, timeout_s=MEASURE_TIMEOUT_S, skin=(J, Wt, names), shapes=shapes, shape_groups=groups)
    if not res["ok"]:
        out.update(error=f"not measured: {res['error']}", outcome=str(res.get("outcome") or ""))
        return out
    data = res["data"]
    out["rows"] = gtr.judge_transfer({**m, "draped": data["draped"], "gate_pose": data["gate_pose"]}, kind)
    out["pose_shapes"] = data.get("pose_shapes")
    out["metrics"].update(draped=data["draped"], gate_pose=data["gate_pose"], pose_shapes=out["pose_shapes"],
                          slot_wait_s=float(res.get("slot_wait_s") or 0.0))
    want = sorted(shapes[0]) if shapes else []
    if sorted((out["pose_shapes"] or {}).get("targets") or []) != want or \
            sorted(t for g in (out["pose_shapes"] or {}).get("groups") or [] for t in g["targets"]) != want:
        out["error"] = "the pose shapes did not come through"
        return out
    if set(data["draped"]) != set(poses):
        out["error"] = "not every pose was measured"
        return out
    if not gtr.transfer_passed(out["rows"]):
        return out
    inv = np.asarray(bundle["inv"], np.int64)
    welded = np.zeros((len(bundle["garment_V"]), 3))
    welded[inv] = V
    moved = dataclasses.replace(
        garment, positions=V, normals=smooth_normals(welded, np.asarray(bundle["garment_F"], np.int64))[inv],
        joints=J, weights=Wt, joint_names=names, joint_parents={},
        targets=list(shapes[1]) if shapes else [], target_names=list(shapes[0]) if shapes else [])
    out["glb"] = glb_mesh.only_garment(glb_mesh.graft(body_glb, moved, name=name, extras={"transfer": True},
                                                      material_overrides={"name": "template"}), name)
    out["ok"] = True
    return out


def anchor_sig(bundle: Mapping[str, Any]) -> str:
    """What the anchoring depended on: the bundle's own drape, the method and its versions. Kept in the record
    (``transfer.anchor_sig``) to tell afterwards which drapes an older method carried; no code decides by it."""
    from app.core import garment_transfer as gtr
    from app.core import garment_transfer_bundle as gtb
    raw = "|".join(str(x) for x in (bundle["glb_sha256"], gtb.DEFAULT_MODE, gtb.DEFAULT_SMOOTH_ITERS,
                                    gtr.ANCHOR_VERSION, int(bundle["bundle_version"]), gtb.POSE_PUSH_VERSION))
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]


def refusal(result: Mapping[str, Any]) -> str:
    """The reason and the measured values of a refused transfer, for the log."""
    bad = [f"{r['check']} {r['value'] if r['value'] is None or isinstance(r['value'], bool) else round(r['value'], 4)}"
           f" (limit {r['limit']})" for r in result.get("rows") or [] if r.get("gate", True) and not r["ok"]]
    return "; ".join([*([result["error"]] if result.get("error") else []), *bad]) or "refused"


def attempt(character_name: str, item_id: str, *, params: Dict[str, Any], sources: Dict[str, str], under: List[str],
            body: Path, base_meta: Mapping[str, Any], scratch: Path, live=None) -> Optional[Dict[str, Any]]:
    """The accepted transfer of the piece for this character, or None (it is draped then). ``{glb (bytes), rows, metrics,
    pose_shapes, transfer (the record's block), source_record, source, cut}``. Never raises."""
    from app.blender import outcome as oc
    from app.core import garment_template as gt
    from app.core import garment_transfer_bundle as gtb
    started = time.monotonic()
    try:
        topology = gtb.template_ids(base_meta)[1]
        found = candidates(character_name, item_id, params=params, texture_sha=gt.texture_sha_of(sources), under=under,
                           topology_id=topology)
        if not found:
            return None
        body_glb = Path(body).read_bytes()
        tv = gtb.body_vertices(body_glb, gtb.template_ids(base_meta)[0])
        if tv is None:
            return None
    except Exception as exc:  # noqa: BLE001 — a Build never fails on the transfer
        logger.warning("Garment transfer of %s for %s not tried (%s: %s)", item_id, character_name,
                       type(exc).__name__, exc)
        return None
    if live:
        live("transfer")
    ranked = []
    for who, rec in found[:MAX_RANKED]:
        try:
            raw, bundle = load_source(who, item_id, rec)
            ranked.append((body_distance(np.asarray(bundle["body_V"]), tv[0]), len(ranked), who, rec, raw, bundle))
        except Exception as exc:  # noqa: BLE001 — one unusable source
            logger.info("Garment transfer of %s from %s to %s: source not usable (%s)", item_id, who, character_name, exc)
    ranked.sort(key=lambda x: x[:2])
    for n, (_dist, _i, who, rec, raw, bundle) in enumerate(ranked[:MAX_TRIES]):
        try:
            garment_targets = ((rec.get("pose_shapes") or {}).get("targets")) or []
            result = carry(raw, bundle, body_glb=body_glb, topology_id=topology, kind=params["kind"],
                           groups=gt.shape_groups(params, long_top=any(t in gt.UPPER_LEG_POSES for t in garment_targets)),
                           poses=gt.measured_poses(params),
                           gate_pose=str((rec.get("metrics") or {}).get("gate_pose") or "rest"),
                           name=f"garment_template_{item_id}", scratch=Path(scratch) / f"transfer{n}",
                           influence={p: (d or {}).get("shapes") or {} for p, d in
                                      ((rec.get("metrics") or {}).get("draped") or {}).items()})
        except Exception as exc:  # noqa: BLE001 — a Build never fails on the transfer
            logger.warning("Garment transfer of %s from %s to %s failed (%s: %s)", item_id, who, character_name,
                           type(exc).__name__, exc)
            continue
        if not result["ok"]:
            logger.info("Garment transfer of %s from %s to %s refused: %s", item_id, who, character_name, refusal(result))
            if oc.is_retryable(result.get("outcome")):       # no Blender, a timeout: the next source would wait as long
                return None
            continue
        plan = cut_plan(who, character_name, item_id, rec)
        if plan is None:                       # the atlas went stale while the transfer ran
            continue
        wall = round(time.monotonic() - started, 2)
        source_metrics = rec.get("metrics") or {}
        result["metrics"].update({k: source_metrics[k] for k in ("bake", "uv") if k in source_metrics})
        result["metrics"]["wall_total_s"] = wall
        logger.info("Garment transfer of %s from %s to %s accepted in %.1f s (try %d)", item_id, who, character_name,
                    wall, n + 1)
        return {**result, "source": who, "source_record": rec, "cut": plan,
                "transfer": {"from_character": who, "from_tsig": rec["tsig"], "glb_sha256": str(bundle["glb_sha256"]),
                             "mode": gtb.DEFAULT_MODE, "anchor_sig": result["anchor_sig"]}}
    return None


# --- housekeeping ---------------------------------------------------------------------------------------------------

def sweep_bundles(character_name: str) -> List[str]:
    """Remove the character's ``.transfer.npz`` files that belong to no drape: their GLB is gone, or is not the one they
    were made from, or the bundle has another ``BUNDLE_VERSION`` (nothing reads it any more). Only files named like a
    bundle (``{item}_{tsig}.transfer.npz``) in the templates folder; called where a new drape is written. An unreadable bundle is no use to anybody and goes too. Never raises."""
    from app.core import garment_template as gt
    from app.core.garment_transfer_bundle import BUNDLE_VERSION
    gone = []
    try:
        files = [p for p in gt.templates_dir(character_name).iterdir() if p.name.endswith(".transfer.npz")]
    except OSError:
        return gone
    for path in files:
        stem = path.name[:-len(".transfer.npz")]
        if not gt._TSIG_RE.fullmatch(stem.rpartition("_")[2]) or not path.is_file():
            continue
        try:
            glb = path.with_name(stem + ".glb")
            if glb.is_file():
                try:
                    with np.load(str(path), allow_pickle=False) as z:
                        made_from = str(z["glb_sha256"]) if int(z["bundle_version"]) == BUNDLE_VERSION else ""
                except Exception:  # noqa: BLE001 — half a file, another format
                    made_from = ""
                if made_from == hashlib.sha256(glb.read_bytes()).hexdigest():
                    continue
            path.unlink()
            gone.append(path.name)
        except OSError as exc:
            logger.debug("Transfer bundle %s not swept: %s", path.name, exc)
    if gone:
        logger.info("Transfer bundles of %s without their drape removed: %s", character_name, ", ".join(gone))
    return gone
