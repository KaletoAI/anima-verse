"""Smoke: the garment transfer in the Build (``app/core/garment_transfer_build.py`` and ``garment_template._build_drape``), in
a temp world, without Blender, hub or template body: the drape, the bundle's arrays and the transfer's own result
(``carry``) are stand-ins, everything about choosing, storing and refusing is the real code.

Usage:
    ./.venv/bin/python scripts/smoke_garment_transfer_build.py

Stand-ins: characters A, B, C, D, E and T with a base-body file each; a body's "template vertices" are 4 points of a
tetrahedron stretched along x by the character's number (T 1.0, A 1.1, B 1.2, C 1.3, D 1.4, E 1.5), so the body distance to
T grows in that order. A drape's GLB is the text ``drape:<character>:<n>`` (n counts the real drapes), its bundle holds
the GLB's sha256 and the body. ``carry`` notes its source and passes or not as the case says.

[1] T has no source -> a real drape; it writes a bundle and one index entry. Then B, same parameters and texture -> carry
    is called once, no drape; the record: state ready, ``transfer`` = {from_character T, from_tsig, glb_sha256 = sha256 of
    T's GLB, mode, anchor_sig}, no ``cut_sig``, rows and pose_shapes from the transfer, the islands copied (same sha256, the
    record names B's own file); no bundle for B and no index entry (a transfer is never a source). ``estimate_s`` of B
    skips the record: the fixed estimate, not its 1.5 s.
[2] ``target_reason``: trousers, a top and a dress "kind"; a corset shell; anything in ``under``; no topology; else "".
[3] ``candidates`` of B while T's record is changed one field at a time -> []: accepted False, a transfer block, shaping,
    inner_collider, colliders, other params, another texture_sha, a lower layer (its tsig then does not come out),
    another tsig; skin showing through in a measured pose (poke_share 0.005, the transfer's own limit; 0.0049 stays a
    source); the index entry with another topology; the bundle missing. Unchanged -> [T]. A kind that is no source any
    more, with its old index entry, record and bundle there and every key right -> no source.
[4] A refused transfer -> a real drape in the same call (state ready, no ``transfer``), and one log line with the failed row
    and its value; carry raising -> the same, no exception; T's GLB changed after its bundle (another sha256) -> carry is
    never called, a real drape.
[5] ``build(force=True)`` with a source there -> carry not called, a real drape.
[6] Sources A, B, C, D, E, T for a new character N at 1.0: all refused -> ``MAX_TRIES`` 3 tries in the order of the bodies
    T (distance 0), A, B — then one drape.
[7] ``decline`` on B's transfer -> 1; the piece is "missing" with REAL_DRAPE_DUE, a second decline -> 0; the next build drapes for
    real although T is there; the record then has no ``transfer`` and the piece is not declined any more.
[13] What the user sees: N with a source for i1 -> the Build step "Template transfer · i1 (CPU ~10 s, 0 hub jobs)"; i7
    without one -> "Template drape · …"; after the build the row's ``transferred_from`` names the source (T's own row ""); the
    route real-drape marks 1, a second call is 409, and the step is a drape again.
[8] ``sweep_bundles``: a bundle without its GLB, one whose GLB is another file and one of another BUNDLE_VERSION go; the matching one and a file that is
    not named like a bundle stay. A new real drape sweeps.
[9] Index: T's folder deleted -> no candidate; the next ``note_source`` drops the entry.
[10] Texture from cut: ``cut_plan`` None while T has no ready atlas; with a ready record + atlas -> its csig, and B's transfer
    carries record and atlas under the same csig: ``cut_info`` "ready", ``build_state`` "done" with 0 jobs. T's back view goes
    along when B has none; B with another back view -> None. A piece with a placket -> None. The atlas deleted -> the
    drape is "missing" with TRANSFER_CUT_STALE.
[14] A source whose cut is out of date (its pattern would be cut anew): T and A draped under cut "cutA", then the cut is
    "cutB" for everybody -> both are due; Build A finds no source and drapes; T then may take A's new drape; A's own is
    never touched again.
[15] "Drape on this body" fails. Judged by the checks, a timeout, or an exception in the drape -> each time B is ready
    again with T's drape, not declined, ``real_drape_failed`` names the reason, no failure record; the next Build
    drapes nothing (no loop); a new click clears the note. A piece that was never a transfer keeps its failure record.
    A request made for another state of the piece (other parameters) does not hide the new state's failure.
[16] A skirt under another piece, carried over: the upper piece's token is ``i16:<tsig>:transfer``, one Build of the upper
    piece makes 1 transfer + 1 drape, a second Build nothing. "Drape on this body" on the skirt -> the upper piece
    is due; its Build drapes skirt and upper once each, the token is ``i16:<tsig>``, a further Build nothing. When the
    skirt's real drape fails instead, the upper's drape over the transfer is ready again: 1 (failed) drape in all.
[17] Texture carried over ([10]'s B): the dialog says so (``can_generate`` False, ``carried_from`` T), ``start`` and the back
    job raise Busy, the route cut/generate answers 409, ``_schedule_cut`` schedules nothing for B but does for T; the
    row names the image jobs of a real drape (0 for a projection piece).
[18] The measure timing out -> one try, then the drape, although three sources are there; ``carry`` hands it
    ``MEASURE_TIMEOUT_S`` 120. The index unreadable -> ``note_source`` raises and the stored index stays; the Build is
    ready all the same. The piece being built in another thread -> ``decline`` raises, the route answers 409.
    ``_copy`` leaves the old file when the copy breaks.
[11] ``only_garment``: a body triangle + a garment triangle (own material, one shape) -> one mesh, the garment's node with
    the same positions, target and target name, both joints still nodes, no buffer view of the body left.
[12] ``smooth_normals``: a cube corner, one of its three faces split into two triangles -> (1, 1, 1) / sqrt(3): the angles
    at the corner are 90, 90 and 45 + 45 degrees (area weights would give the same here, a plain mean of the four
    triangles (1, 1, 2) / sqrt(6)).
"""
import hashlib
import json
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="smoke-transfer-build-"))
os.environ["STORAGE_DIR"], os.environ["INSTANCE_DIR"] = str(TMP / "world"), str(TMP / "instance")
for _d in ("world", "instance"):
    (TMP / _d).mkdir()

from app.core import paths  # noqa: E402

paths.init(TMP / "world")
paths.init_instance(TMP / "instance")
from app.core import config, db  # noqa: E402

config.load(TMP / "world" / "config.json", TMP / "instance" / "config.json")
db.init_schema()

import numpy as np  # noqa: E402

from app.core import base_body, bust_shaping, garment_cut_texture as gct, garment_template as gt  # noqa: E402
from app.core import garment_template_views as tviews  # noqa: E402
from app.core import garment_transfer_build as gtx, garment_transfer_bundle as gtb, glb_mesh  # noqa: E402
from app.core.garment_store import read_record, write_record  # noqa: E402
from app.models.character import get_character_dir  # noqa: E402
from app.models.inventory import add_item  # noqa: E402

FAILS = []


def check(label, ok, got=None):
    print(("PASS " if ok else "FAIL ") + label + ("" if ok else f"  got: {got!r}"))
    if not ok:
        FAILS.append(label)


WIDTH = {"T": 1.0, "A": 1.1, "B": 1.2, "C": 1.3, "D": 1.4, "E": 1.5, "N": 1.0}
TETRA = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float)
SHA = {}
for _c in WIDTH:
    folder = get_character_dir(_c) / "model3d"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "base_x.glb").write_bytes(f"body:{_c}".encode())
    (folder / "base_x.json").write_text(json.dumps({"template_id": "tpl", "topology_id": "topo"}))
    SHA[_c] = hashlib.sha256(f"body:{_c}".encode()).hexdigest()
base_body.current_base = lambda name, profile=None: ("base_x", SHA[name])
gt.base_meta_for = lambda name, sha: {"template_id": "tpl", "topology_id": "topo"}
gtb.template_ids = lambda meta: ("tpl", "topo")
gtb.body_vertices = lambda raw, tid: (TETRA * [WIDTH[raw.decode().split(":")[1]], 1, 1], np.arange(4))
TEX = {"front": "f.png", "back": "b.png", "source": "item_image"}
gt.texture_sources = lambda name, item_id: dict(TEX)
gt.texture_sha_of = lambda sources: "texsha"
bust_shaping.prepare = lambda body, item_id, item, lower, folder, **k: (body, None, None)
gt.body_colliders = lambda *a, **k: []
DRAPES, TRIES, MODE = [], [], {"pass": True, "raise": False}
WHO = {}
_real_build_drape = gt._build_drape


def _spy_build(name, item_id, **k):
    WHO["now"] = name
    return _real_build_drape(name, item_id, **k)


gt._build_drape = _spy_build


def fake_drape(run_one, colliders, own):
    DRAPES.append(WHO["now"])
    if MODE.get("drape") == "raise":
        raise RuntimeError("drape broke")
    if MODE.get("drape"):
        return ({"ok": False, "glb": None, "outputs": {}, "data": {"drape": {}}, "rows": [{"check": "stretch_max", "ok": False}],
                 "outcome": MODE["drape"], "error": "stretch_max 1.9 (limit 1.3)", "log_tail": ""}, {"mode": "full", "failed": []})
    out = TMP / "run"
    out.mkdir(exist_ok=True)
    (out / "t.glb").write_text(f"drape:{WHO['now']}:{len(DRAPES)}")
    (out / "islands.json").write_text(json.dumps({"version": 1, "atlas_px": 64, "px_per_cm": 2.0,
                                                  "islands": [{"name": "back", "part": "body", "side": "back"}]}))
    return ({"ok": True, "glb": str(out / "t.glb"), "outputs": {"glb": str(out / "t.glb"), "islands": str(out / "islands.json")},
             "data": {"drape": {}}, "rows": [{"check": "x", "ok": True}], "outcome": "ok", "error": "", "log_tail": ""},
            {"mode": "full", "failed": []})


gt.drape_with_fallback = fake_drape


def fake_bundle(target, *, drape_glb, body_glb, base_meta, src_npz=None, kind=None):
    target.unlink(missing_ok=True)
    np.savez(str(target).removesuffix(".npz"), glb_sha256=hashlib.sha256(Path(drape_glb).read_bytes()).hexdigest(),
             body_V=gtb.body_vertices(Path(body_glb).read_bytes(), "tpl")[0], bundle_version=gtb.BUNDLE_VERSION)
    return {"file": target.name}


def fake_load(path):
    with np.load(str(path), allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


gtb.write_for_drape, gtb.load = fake_bundle, fake_load
SHAPES = {"version": 2, "targets": ["pose_sit"], "groups": []}


def fake_carry(raw, bundle, **k):
    TRIES.append(raw.decode().split(":")[1])
    if MODE["raise"]:
        raise RuntimeError("boom")
    ok = MODE["pass"]
    return {"ok": ok, "rows": [{"check": "stretch_max", "value": 1.2 if ok else 1.4142, "limit": 1.3, "ok": ok, "gate": True}],
            "metrics": {"transfer": {}, "wall_total_s": 1.5}, "glb": b"carried" if ok else None, "error": "",
            "outcome": MODE.get("outcome", ""), "pose_shapes": SHAPES, "anchor_sig": gtx.anchor_sig(bundle)}


_real_carry, gtx.carry = gtx.carry, fake_carry
LOG = []


class _Keep(logging.Handler):
    def emit(self, record):
        LOG.append(record.getMessage())


gtx.logger.addHandler(_Keep())


def item(item_id, **params):
    add_item(item_id, category="outfit_piece", item_id=item_id,
             outfit_piece={"slots": ["bottom"], "mesh_mode": "template", "lift": 0})
    gt.set_params(item_id, {"kind": "skirt", "texture": "projection", **params})
    from app.models.inventory import get_item
    return gt.params_of(get_item(item_id))


def build(who, item_id, **k):
    n, t = len(DRAPES), len(TRIES)
    st = gt.build(who, item_id, profile={}, lower=[], **k)
    return st, len(DRAPES) - n, TRIES[t:]


def cands(who, item_id, params, topology="topo", under=()):
    return [c for c, _r in gtx.candidates(who, item_id, params=params, texture_sha="texsha", under=list(under),
                                          topology_id=topology)]


try:
    # [1]
    P1 = item("i1")
    st, drapes, tries = build("T", "i1")
    rec_t = st["record"]
    entries = gtx.index_entries("i1")
    check("[1] no source: a real drape, one index entry", st["state"] == "ready" and drapes == 1 and tries == []
          and [e["character"] for e in entries] == ["T"] and entries[0]["tsig"] == rec_t["tsig"], (st["state"], entries))
    st, drapes, tries = build("B", "i1")
    rec = st["record"]
    want = {"from_character": "T", "from_tsig": rec_t["tsig"], "glb_sha256": hashlib.sha256(b"drape:T:1").hexdigest(),
            "mode": gtb.DEFAULT_MODE}
    check("[1] B: carried over, no drape", st["state"] == "ready" and drapes == 0 and tries == ["T"]
          and Path(st["path"]).read_bytes() == b"carried", (st["state"], drapes, tries))
    check("[1] record: transfer block, no cut_sig, rows, pose_shapes, islands", {k: v for k, v in rec["transfer"].items()
          if k != "anchor_sig"} == want and len(rec["transfer"]["anchor_sig"]) == 12 and "cut_sig" not in rec
          and rec["rows"][0]["check"] == "stretch_max" and rec["pose_shapes"] == SHAPES and rec["accepted"] is True
          and rec["islands"]["sha256"] == rec_t["islands"]["sha256"]
          and rec["islands"]["file"] == gt.islands_path("B", "i1", rec["tsig"]).name
          and gt.islands_path("B", "i1", rec["tsig"]).is_file(), rec)
    check("[1] a transfer is no source: no bundle, no index entry", not gt.transfer_path("B", "i1", rec["tsig"]).exists()
          and [e["character"] for e in gtx.index_entries("i1")] == ["T"])
    check(f"[1] estimate_s skips the transfer: {gt.estimate_s('B', 'i1')}", gt.estimate_s("B", "i1") == gt.CPU_ESTIMATE_S)

    # [2]
    def why(params, under=(), topology="topo"):
        return gtx.target_reason("C", "i1", params=params, under=list(under), topology_id=topology)
    corset = gt.corset_top
    gt.corset_top = lambda p: bool(p.get("_corset"))
    got = [why({**P1, "kind": "trousers"}), why({**P1, "_corset": 1}), why(P1, under=["x:1"]), why(P1, topology=""), why(P1)]
    blocked = [why({**P1, "kind": k}) for k in ("top", "dress")]
    gt.corset_top = corset
    check(f"[2] {got}", got[0] == "kind" and got[1] == "corset shell" and all(got[2:4]) and got[4] == ""
          and blocked == ["kind", "kind"], (got, blocked))

    # [3]
    path_t = gt.drape_path("T", "i1", rec_t["tsig"]).with_suffix(".json")
    kept = read_record(path_t)
    check("[3] unchanged: [T]", cands("C", "i1", P1) == ["T"], cands("C", "i1", P1))
    lower_sig = gt.tsig(kept["params"], base_sha=kept["base_model_sha256"], texture_sha="texsha", lower=["bra:1"])
    for name, change in {"accepted": {"accepted": False}, "transfer": {"transfer": {"from_character": "Z"}},
                         "shaping": {"shaping": {"x": 1}}, "inner_collider": {"inner_collider": {"mode": "x"}},
                         "colliders": {"colliders": ["bra"]}, "params": {"params": {**kept["params"], "length_m": 0.9}},
                         "texture": {"texture_sha": "other"}, "tsig": {"tsig": lower_sig},
                         "poke": {"metrics": {"draped": {"rest": {"poke_share": 0.0}, "sit": {"poke_share": 0.005}}}}}.items():
        write_record(path_t, {**kept, **change})
        check(f"[3] T's record with another {name}: []", cands("C", "i1", P1) == [], cands("C", "i1", P1))
    write_record(path_t, {**kept, "metrics": {"draped": {"sit": {"poke_share": 0.0049}}}})
    check("[3] poke 0.0049 in a pose: still a source", cands("C", "i1", P1) == ["T"])
    top = {**kept["params"], "kind": "top"}
    top_sig = gt.tsig(top, base_sha=kept["base_model_sha256"], texture_sha="texsha", lower=[])
    for suffix in (".glb", ".transfer.npz"):
        shutil.copyfile(path_t.with_name(f"i1_{kept['tsig']}{suffix}"), path_t.with_name(f"i1_{top_sig}{suffix}"))
    write_record(path_t.with_name(f"i1_{top_sig}.json"), {**kept, "params": top, "tsig": top_sig})
    entry = {**gtx.index_entries("i1")[0], "tsig": top_sig, "key": gtx.source_key(top, "texsha")}
    check("[3] an old entry of a kind that is no source", gtx.source_record(entry, "i1", entry["key"], "topo") is None)
    kinds, gtb.SOURCE_KINDS = gtb.SOURCE_KINDS, ("skirt", "top")
    behind, gt.cut_behind = gt.cut_behind, lambda *a, **k: False       # the copied record names the skirt's cut
    check("[3] ... and only the kind refuses it", gtx.source_record(entry, "i1", entry["key"], "topo") is not None)
    gtb.SOURCE_KINDS, gt.cut_behind = kinds, behind
    for p in path_t.parent.glob(f"i1_{top_sig}*"):
        p.unlink()
    # a drape over a lower layer: every field consistent, only the key does not come out of an empty token list
    for suffix in (".glb", ".transfer.npz"):
        shutil.copyfile(path_t.with_name(f"i1_{kept['tsig']}{suffix}"), path_t.with_name(f"i1_{lower_sig}{suffix}"))
    write_record(path_t.with_name(f"i1_{lower_sig}.json"), {**kept, "tsig": lower_sig})
    entry = {**gtx.index_entries("i1")[0], "tsig": lower_sig}
    check("[3] a drape over a lower layer is no source", gtx.source_record(entry, "i1", entry["key"], "topo") is None)
    for p in path_t.parent.glob(f"i1_{lower_sig}*"):
        p.unlink()
    write_record(path_t, kept)
    check("[3] another topology: []", cands("C", "i1", P1, topology="topo2") == [])
    bundle_t = gt.transfer_path("T", "i1", rec_t["tsig"])
    moved = bundle_t.with_name("aside")
    bundle_t.rename(moved)
    check("[3] bundle missing: []", cands("C", "i1", P1) == [])
    moved.rename(bundle_t)

    # [4]
    MODE["pass"] = False
    LOG.clear()
    st, drapes, tries = build("C", "i1")
    check("[4] refused -> draped", st["state"] == "ready" and drapes == 1 and tries == ["T"] and "transfer" not in st["record"],
          (st["state"], drapes, tries))
    check("[4] the log names row, value and limit", any("refused: stretch_max 1.4142 (limit 1.3)" in x for x in LOG), LOG)
    MODE.update({"pass": True, "raise": True})
    P4 = item("i4")
    build("T", "i4")
    st, drapes, tries = build("C", "i4")
    check("[4] carry raises -> draped", st["state"] == "ready" and drapes == 1 and tries == ["T"], (drapes, tries))
    MODE["raise"] = False
    P4b = item("i4b")
    st, _d, _t = build("T", "i4b")
    Path(st["path"]).write_bytes(b"drape:T:changed")
    st, drapes, tries = build("C", "i4b")
    check("[4] T's GLB is not the bundle's -> never carried, draped", drapes == 1 and tries == [] and st["state"] == "ready",
          (drapes, tries))

    # [5]
    P5 = item("i5")
    build("T", "i5")
    st, drapes, tries = build("C", "i5", force=True)
    check("[5] force -> a real drape", drapes == 1 and tries == [] and "transfer" not in st["record"], (drapes, tries))

    # [6]
    P6 = item("i6")
    for who in ("E", "C", "T", "A", "D", "B"):
        build(who, "i6", force=True)
    MODE["pass"] = False
    st, drapes, tries = build("N", "i6")
    MODE["pass"] = True
    check(f"[6] tries {tries}", tries == ["T", "A", "B"] and drapes == 1 and gtx.MAX_TRIES == 3, (tries, drapes))

    # [7]
    n1, n2 = gtx.decline("B", "i1"), gtx.decline("B", "i1")
    st = gt.drape_state("B", "i1", base_sha=SHA["B"], lower=[])
    check("[7] declined: missing, REAL_DRAPE_DUE", (n1, n2) == (1, 0) and st["state"] == "missing"
          and st["reason"] == gt.REAL_DRAPE_DUE and gtx.declined("B", "i1"), (n1, n2, st))
    st, drapes, tries = build("B", "i1")
    check("[7] the next build drapes for real", drapes == 1 and tries == [] and st["state"] == "ready"
          and "transfer" not in st["record"] and not gtx.declined("B", "i1"), (drapes, tries, st["record"].get("transfer")))

    # [13]
    from types import SimpleNamespace
    from app.core import figure, figure_build
    from app.routes import figure as figure_routes
    figure.worn_sets = lambda name, pieces=None, profile=None: SimpleNamespace(own=[], template=["i6"])
    step = figure_build._template_step("N", "i1", SimpleNamespace(pieces={}), {})
    check(f"[13] step label {step.label!r}", step.label == "Template transfer · i1 (CPU ~10 s, 0 hub jobs)" and step.jobs == 0,
          step)
    step = figure_build._template_step("N", "i7", SimpleNamespace(pieces={}), {}) if item("i7") else None
    check(f"[13] without a source: {step.label!r}", step.label.startswith("Template drape · i7"), step)
    build("N", "i1")
    from app.models.inventory import get_item

    def row13(who):
        return figure_build._template_row(who, "i1", get_item("i1"), SimpleNamespace(own=[]), {})["transferred_from"]
    first = row13("N")
    figure_routes._require_character = lambda name: None
    answer = figure_routes.request_real_drape("N", "i1", {})
    try:
        figure_routes.request_real_drape("N", "i1", {})
        code = 200
    except figure_routes.HTTPException as exc:
        code = exc.status_code
    step = figure_build._template_step("N", "i1", SimpleNamespace(pieces={}), {})
    check(f"[13] row {first!r}, route {answer}, again {code}, then {step.label!r}", first in ("T", "B", "C") and row13("T") == ""
          and answer == {"item_id": "i1", "marked": 1} and code == 409 and step.label.startswith("Template drape · i1"))

    # [8]
    folder = gt.templates_dir("B")
    good = gt.transfer_path("B", "i1", st["record"]["tsig"])
    shutil.copyfile(good, folder / "i1_aaaaaaaaaaaa.transfer.npz")
    shutil.copyfile(good, folder / "i1_bbbbbbbbbbbb.transfer.npz")
    (folder / "i1_bbbbbbbbbbbb.glb").write_bytes(b"another drape")
    (folder / "notes.transfer.npz").write_bytes(b"x")
    (folder / "i1_cccccccccccc.glb").write_bytes(b"old version")
    np.savez(str(folder / "i1_cccccccccccc.transfer"), glb_sha256=hashlib.sha256(b"old version").hexdigest(),
             bundle_version=gtb.BUNDLE_VERSION - 1)
    gone = sorted(gtx.sweep_bundles("B"))
    check(f"[8] swept {gone}", gone == ["i1_aaaaaaaaaaaa.transfer.npz", "i1_bbbbbbbbbbbb.transfer.npz",
                                              "i1_cccccccccccc.transfer.npz"] and good.is_file()
          and (folder / "notes.transfer.npz").is_file() and (folder / "i1_bbbbbbbbbbbb.glb").is_file(), gone)
    shutil.copyfile(good, folder / "i1_aaaaaaaaaaaa.transfer.npz")
    build("B", "i5", force=True)
    check("[8] a new drape sweeps", not (folder / "i1_aaaaaaaaaaaa.transfer.npz").exists() and good.is_file())

    # [10] before [9], which deletes T
    P10 = item("i10", texture="cut")
    gct.item_sha = lambda item_id: "picsha"
    st, _d, _t = build("T", "i10")
    rt = st["record"]
    check("[10] no atlas: cut_plan None", gtx.cut_plan("T", "B", "i10", rt) is None)
    vdir = tviews.views_dir("T")
    vdir.mkdir(parents=True, exist_ok=True)
    tviews.view_path("T", "i10", "back").write_bytes(b"back view")
    tviews.view_path("T", "i10", "back").with_suffix(".json").write_text(json.dumps({"accepted": True}))
    sig = gt.cut_info("T", "i10", rt)["csig"]
    stem = gct._stem("T", "i10", sig)
    gct.cut_dir("T").mkdir(parents=True, exist_ok=True)
    gct._file(stem, ".atlas.png").write_bytes(b"atlas")
    write_record(gct._file(stem, ".json"), {"csig": sig, "state": "ready", "islands_sha": rt["islands"]["sha256"],
                                            "sleeve_print": P10.get("sleeve_print") or "plain",
                                            "trim_style": gct.trim_style_of("i10")})
    plan = gtx.cut_plan("T", "B", "i10", rt)
    check("[10] ready atlas: its csig + T's back view", plan == {"csig": sig, "back_view": str(tviews.view_path("T", "i10", "back"))},
          plan)
    placket_of = gct.placket_of
    gct.placket_of = lambda i: ("buttons", 5, "top", "none")
    check("[10] a placket: None", gtx.cut_plan("T", "B", "i10", rt) is None)
    gct.placket_of = placket_of
    st, drapes, tries = build("B", "i10")
    info = gt.cut_info("B", "i10", st["record"])
    due = gct.build_state("B", "i10", profile={})
    check("[10] B: carried with the atlas, no image job", drapes == 0 and info["cut_state"] == "ready" and info["csig"] == sig
          and gct.atlas_path("B", "i10", sig).read_bytes() == b"atlas" and (due["state"], due["jobs"]) == (gct.BUILD_DONE, 0)
          and gct.back_sha("B", "i10") == gct.back_sha("T", "i10"), (drapes, info, due))
    # [17]
    from app.core import garment_template_cut as gtc
    figure.worn_sets = lambda name, pieces=None, profile=None: SimpleNamespace(own=[], template=["i10"], pieces={"b": "i10"})
    scheduled = []
    schedule, gtc.schedule = gtc.schedule, lambda who, i: scheduled.append(who)
    shown = gct.dialog_state("B", "i10")
    refused = []
    for call in (lambda: gct.start("B", "i10"), lambda: gct.set_back_job("B", "i10", "render", render=True)):
        try:
            call()
            refused.append("started")
        except gct.Busy as exc:
            refused.append(str(exc))
    try:
        figure_routes.generate_template_cut("B", "i10", figure_routes.TemplateCutRequest(), {})
        code = 200
    except figure_routes.HTTPException as exc:
        code = exc.status_code
    figure_routes._schedule_cut("B", "i10")
    figure_routes._schedule_cut("T", "i10")
    gtc.schedule = schedule
    text = "Texture carried over from T — Drape on this body first"
    check("[17] dialog, start, back job, route, schedule", shown["can_generate"] is False and shown["carried_from"] == "T"
          and shown["blocked_reason"].format(character="T") == text and refused == [text, text] and code == 409
          and scheduled == ["T"] and (gt.params_of(get_item("i10")).get("back_job") or "auto") == "auto",
          (shown["can_generate"], shown["blocked_reason"], refused, code, scheduled))
    jobs = [figure_build._template_row("B", i, get_item(i), SimpleNamespace(own=[]), {})["real_drape_jobs"] for i in ("i10", "i1")]
    check(f"[17] image jobs of a real drape {jobs}", jobs[0] >= 1 and jobs[1] == 0, jobs)
    tviews.view_path("B", "i10", "back").write_bytes(b"B's own back")
    check("[10] B with another back view: None", gtx.cut_plan("T", "B", "i10", rt) is None)
    stale = gt.drape_state("B", "i10", base_sha=SHA["B"], lower=[])
    check("[10] ... and its carried atlas is out of date", (stale["state"], stale["reason"]) == ("missing", gt.TRANSFER_CUT_STALE),
          stale)
    shutil.copyfile(tviews.view_path("T", "i10", "back"), tviews.view_path("B", "i10", "back"))
    check("[10] T's back view again: ready", gt.drape_state("B", "i10", base_sha=SHA["B"], lower=[])["state"] == "ready")
    gct.atlas_path("B", "i10", sig).unlink()
    stale = gt.drape_state("B", "i10", base_sha=SHA["B"], lower=[])
    check("[10] atlas gone: missing", (stale["state"], stale["reason"]) == ("missing", gt.TRANSFER_CUT_STALE), stale)

    # [9]
    shutil.rmtree(gt.templates_dir("T"))
    check("[9] T's files gone: no candidate", cands("D", "i4", P4) == [c for c in ("C",)], cands("D", "i4", P4))
    build("A", "i4", force=True)
    check("[9] the next write drops T", [e["character"] for e in gtx.index_entries("i4")] == ["A", "C"], gtx.index_entries("i4"))

    # [15]
    item("i15")
    build("A", "i15", force=True)
    for mode, reason in (("failed", "stretch_max 1.9"), ("timeout", gt.LEFT_DUE["timeout"]), ("raise", "drape broke")):
        st, drapes, tries = build("B", "i15")
        gtx.decline("B", "i15")
        noted = "real_drape_failed" in read_record(gt.drape_path("B", "i15", st["tsig"]).with_suffix(".json"))["transfer"]
        MODE["drape"] = mode
        LOG.clear()
        try:
            st, drapes, tries = build("B", "i15")
        except RuntimeError:
            st, drapes, tries = gt.drape_state("B", "i15", base_sha=SHA["B"], lower=[]), 1, []
        block = (st.get("record") or {}).get("transfer") or {}
        ok = (st["state"] == "ready" and drapes == 1 and tries == [] and Path(st["path"]).read_bytes() == b"carried" and not noted
              and "declined" not in block and reason in block.get("real_drape_failed", {}).get("error", "")
              and not gt.failed_path("B", "i15", st["tsig"]).exists() and any("carried over from another" in x for x in LOG))
        again = build("B", "i15")
        row = figure_build._template_row("B", "i15", get_item("i15"), SimpleNamespace(own=[]), {})
        check(f"[15] {mode}: the transfer stays, nothing due", ok and again[1:] == (0, []) and reason in row["real_drape_failed"]
              and row["transferred_from"] == "A", (st, drapes, tries, again[1:], LOG))
    gtx.decline("B", "i15")
    gt.set_params("i15", {**gt.params_of(get_item("i15")), "length_m": 0.7})
    MODE["drape"] = "failed"
    st, drapes, tries = build("B", "i15")
    check("[15] a request for another state: the failure is recorded", st["state"] == "failed" and drapes == 1, (st, drapes))
    st, drapes, tries = build("C", "i15")
    check("[15] never a transfer: an ordinary failure", st["state"] == "failed" and drapes == 1, (st, drapes))
    MODE["drape"] = ""

    # [16]
    item("i16")
    item("i16up", length_m=0.6)
    build("A", "i16", force=True)
    inner = gt.inner_pieces
    gt.inner_pieces = lambda i, kind, lower: ([("i16", get_item("i16"))], []) if i == "i16up" and lower else ([], [])

    def both(who):
        n, t = len(DRAPES), len(TRIES)
        st = gt.build(who, "i16up", profile={}, lower=["i16"])
        toks = gt.under_tokens(who, "i16up", gt.params_of(get_item("i16up")), base_sha=SHA[who], lower=["i16"],
                               item=get_item("i16up"))
        return st, len(DRAPES) - n, len(TRIES) - t, toks[0]

    def upper(who):
        return gt.drape_state(who, "i16up", base_sha=SHA[who], lower=["i16"])
    for who, fails in (("B", False), ("C", True)):
        one, two = both(who), both(who)
        tsig = gt.drape_state(who, "i16", base_sha=SHA[who], lower=[])["tsig"]
        check(f"[16] {who}: transfer + drape in one Build, then nothing", one[0]["state"] == "ready" and one[1:3] == (1, 1)
              and two[1:3] == (0, 0) and one[3] == f"i16:{tsig}:transfer" and "transfer" not in one[0]["record"], (one[1:], two[1:]))
        gtx.decline(who, "i16")
        due = upper(who)["state"]
        MODE["drape"] = "failed" if fails else ""
        three = both(who)
        MODE["drape"] = ""
        four = both(who)
        if fails:
            check("[16] the skirt's real drape fails: the upper drape serves on", due == "missing" and three[0]["state"] == "ready"
                  and three[1:3] == (1, 0) and three[0]["tsig"] == one[0]["tsig"] and four[1:3] == (0, 0), (due, three, four[1:]))
        else:
            check("[16] the skirt draped for real: the upper once more, then nothing", due == "missing"
                  and three[0]["state"] == "ready" and three[1:3] == (2, 0) and three[3] == f"i16:{tsig}"
                  and three[0]["tsig"] != one[0]["tsig"] and four[1:3] == (0, 0), (due, three[1:], four[1:]))
    gt.inner_pieces = inner

    # [18]
    item("i18")
    for who in ("A", "B", "C"):
        build(who, "i18", force=True)
    MODE.update({"pass": False, "outcome": "timeout"})
    st, drapes, tries = build("N", "i18")
    MODE.update({"pass": True, "outcome": ""})
    check("[18] a timeout ends the tries", len(tries) == 1 and drapes == 1 and st["state"] == "ready", (tries, drapes))
    import inspect
    import threading
    check("[18] the measure's limit is 120 s", gtx.MEASURE_TIMEOUT_S == 120
          and "timeout_s=MEASURE_TIMEOUT_S" in inspect.getsource(_real_carry)
          and "timeout_s" in inspect.signature(gtb.measure).parameters)
    before = gtx.index_entries("i18")
    get_connection = db.get_connection

    def broken():
        raise RuntimeError("database is locked")
    db.get_connection = broken
    try:
        gtx.note_source("D", st["record"], "topo")
        raised = False
    except RuntimeError:
        raised = True
    db.get_connection = get_connection
    check("[18] an unreadable index is not overwritten", raised and gtx.index_entries("i18") == before and len(before) == 4, before)
    item("i19")
    build("A", "i19", force=True)
    build("B", "i19")
    held, go_on = threading.Event(), threading.Event()

    def hold():
        with gt.build_lock("B", "i19"):
            held.set()
            go_on.wait(20)
    th = threading.Thread(target=hold)
    th.start()
    held.wait(20)
    figure.worn_sets = lambda name, pieces=None, profile=None: SimpleNamespace(own=[], template=["i19"], pieces={})
    try:
        figure_routes.request_real_drape("B", "i19", {})
        code = 200
    except figure_routes.HTTPException as exc:
        code = exc.status_code
    go_on.set()
    th.join()
    check("[18] a click while the piece is built: 409, nothing marked", code == 409 and not gtx.declined("B", "i19"), code)
    old = TMP / "old.png"
    old.write_bytes(b"old")
    copyfile = shutil.copyfile

    def half(src, dst):
        Path(dst).write_bytes(b"ha")
        raise OSError("disk full")
    shutil.copyfile = half
    try:
        gtx._copy(path_t, old)
    except OSError:
        pass
    shutil.copyfile = copyfile
    check("[18] a broken copy leaves the old file", old.read_bytes() == b"old" and not list(TMP.glob(".old.png*")))

    # [14] last: it replaces the cut's key
    from app.core import garment_template_cut as gtc
    CUT = {"sig": "cutA"}
    gtc.sig_of = lambda *a, **k: (CUT["sig"], "", [])
    item("i14")
    build("T", "i14")
    build("A", "i14", force=True)
    CUT["sig"] = "cutB"
    due = [gt.drape_state(w, "i14", base_sha=SHA[w], lower=[])["state"] for w in ("T", "A")]
    a = build("A", "i14")
    t = build("T", "i14")
    check("[14] a source with an outdated cut is none", due == ["missing", "missing"] and a[1:] == (1, [])
          and "transfer" not in a[0]["record"] and t[1:] == (0, ["A"]) and build("A", "i14")[1:] == (0, []), (due, a[1:], t[1:]))

    # [11]
    def tri_mesh(z, joints):
        return np.array([[0, 0, z], [1, 0, z], [0, 1, z]], np.float32)
    ident = np.tile(np.eye(4, dtype=np.float32).ravel(), (2, 1))
    blob, views, accs = bytearray(), [], []

    def acc(a, comp, kind):
        a = np.asarray(a)
        blob.extend(b"\0" * (-len(blob) % 4))
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": a.nbytes})
        blob.extend(a.tobytes())
        accs.append({"bufferView": len(views) - 1, "componentType": comp, "count": len(a), "type": kind,
                     **({"min": a.min(0).tolist(), "max": a.max(0).tolist()} if kind == "VEC3" else {})})
        return len(accs) - 1
    prim = {"attributes": {"POSITION": acc(tri_mesh(0, 0), 5126, "VEC3"), "TEXCOORD_0": acc(np.zeros((3, 2), np.float32), 5126, "VEC2"),
                           "JOINTS_0": acc(np.zeros((3, 4), np.uint16), 5123, "VEC4"),
                           "WEIGHTS_0": acc(np.tile(np.array([1, 0, 0, 0], np.float32), (3, 1)), 5126, "VEC4")},
            "indices": acc(np.array([0, 1, 2], np.uint32), 5125, "SCALAR"), "material": 0}
    ibm = acc(ident, 5126, "MAT4")
    body = glb_mesh.pack_glb({
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0, 2]}],
        "nodes": [{"name": "Hips", "children": [1]}, {"name": "Spine"}, {"name": "Body", "mesh": 0, "skin": 0}],
        "meshes": [{"primitives": [prim]}], "skins": [{"joints": [0, 1], "inverseBindMatrices": ibm, "skeleton": 0}],
        "materials": [{"name": "skin"}], "accessors": accs, "bufferViews": views, "buffers": [{"byteLength": len(blob)}]},
        bytes(blob))
    G = glb_mesh.GarmentMesh(positions=tri_mesh(0.5, 0), normals=np.tile(np.array([0, 0, 1], np.float32), (3, 1)),
                             uvs=np.zeros((3, 2), np.float32), indices=np.array([[0, 1, 2]]), joints=np.zeros((3, 4), np.int64),
                             weights=np.tile(np.array([1, 0, 0, 0], np.float32), (3, 1)), joint_names=["Hips"],
                             targets=[np.full((3, 3), 0.25, np.float32)], target_names=["pose_sit"])
    full = glb_mesh.graft(body, G, name="garment_cloth", extras={})
    cut = glb_mesh.only_garment(full, "garment_cloth")
    back = glb_mesh.garment_arrays(cut)
    j = glb_mesh._parse(cut, "x")["gltf"]
    used = {a["bufferView"] for a in j["accessors"]}
    check("[11] only the garment is left", len(j["meshes"]) == 1 and len(j["materials"]) == 1 and j["materials"][0].get("name") != "skin"
          and np.array_equal(back.positions, G.positions) and list(back.target_names) == ["pose_sit"]
          and np.allclose(back.targets[0], 0.25) and {"Hips", "Spine"} <= {n.get("name") for n in j["nodes"]}
          and used == set(range(len(j["bufferViews"]))) and len(cut) < len(full), (len(j["meshes"]), j.get("materials")))

    # [12]
    V12 = np.array([[0, 0, 0], [-1, 0, 0], [0, -1, 0], [0, 0, -1], [-1, -1, 0]], float)
    F12 = np.array([[0, 1, 4], [0, 4, 2], [0, 2, 3], [0, 3, 1]])     # +z in two halves, +x, +y
    n12 = gtx.smooth_normals(V12, F12)[0]
    check(f"[12] corner normal {np.round(n12, 6).tolist()}", np.abs(n12 - 1 / np.sqrt(3)).max() <= 1e-12, n12)
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n{'ALL PASS' if not FAILS else f'{len(FAILS)} FAILED'}")
sys.exit(1 if FAILS else 0)
