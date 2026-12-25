#!/usr/bin/env python3
"""Smoke: the hair mode SAFE-Hair — the img2strands category and the hair_strands_image occasion, the .npz strand
reader, the hairstyle's options, the job fingerprint, the hairline pull, the scalp layer's cut and the strand mode.

Usage:  ./.venv/bin/python scripts/smoke_safehair.py

No server, no world DB, no network: pure functions; the storage is a temp dir (nothing is written into it beyond
the reader's own fixtures), the fingerprint's inputs are stubbed.

EXPECTED VALUES, DERIVED BY HAND
[1] Catalog: backend_fits("hair_strands_image", mesh/img2strands) True; mesh/img2hair, mesh/txt2hair and
    mesh/img2mesh False; backend_fits("hair_mesh" | "hair_strands" | "mesh_humanoid", mesh/img2strands) False. The
    occasion: media mesh, category img2strands, NOT character_scoped (no per-character backend field),
    requires_chain False; its hint names openai_mesh, SAFE-Hair and img2strands. Schema: "img2strands" is a
    category choice, exactly one note is visible for it and names SAFE-Hair and hair_strands_image;
    hairstyle_default_mode offers "safehair".
[2] _strand_image_alias_params({"mesh_name": "demo_safehair", "seed": 2, "alias_params": {"input_curl_gain": 0.0,
    "input_refine": False, "input_export_mesh": False, "input_bogus": 1, "seed": 9, "input_name": "x"}}) on an
    alias declaring {input_name, seed, input_curl_gain, input_refine, input_export_mesh, input_refine_iters} with
    extra_params {"input_refine_iters": 300, "input_curl_gain": 1.3, "input_foo": 1}
      == {"input_name": "demo_safehair", "seed": 2, "input_refine_iters": 300, "input_curl_gain": 0.0,
          "input_refine": False, "input_export_mesh": False}
    — the hairstyle's option wins over the entry's value, the job's name and seed are never overridden, undeclared
    names are dropped.
[3] Reader. A job folder with demo.npz (points = 3 strands x 4 points, float32, MILLIMETRES: strand i point j =
    (10 i, 1700 - 100 j, 5)) and info.json {version "qm-safehair-1", strands 3, points_per_strand 4,
    units_native "mm", hair_color_srgb "a05a2c"}:
    name_headless_strands -> demo_strands.npz (a second call: None, nothing renamed);
    read_strand_job: strands (3, 4, 3) float32 in METRES — strand 2 point 3 = (0.02, 1.4, 0.005); head_V None;
    generator "safehair". info strands 4 -> StrandFileError; units_native "furlong" -> StrandFileError; a second
    .npz beside an unnamed one -> StrandFileError. An info without version -> generator "haar".
[4] Options. safehair_options({}) == {"safehair_waves": "picture", "safehair_outline": "picture"} (the first
    choice of each); an unknown stored value reads as the default. safehair_alias_params:
      default                       -> {"input_curl_gain": 1.3, "input_refine": True,  "input_export_mesh": False}
      waves straight, outline free  -> {"input_curl_gain": 0.0, "input_refine": False, "input_export_mesh": False}
      waves strong                  -> input_curl_gain 2.5
    set_hairstyle_settings(…, {"safehair_waves": "curly"}) -> ValueError naming safehair_waves (before any
    storage access). Both keys are SETTING_KEYS. HAIR_MODES == BUILT_MODES == (hairdeck, haar, safehair, body);
    FITTED_MODES drops body; STRAND_MODES == (haar, safehair).
[5] Store. steps_for("hair", "safehair") == ("haar", "fit") (HAAR's steps); STRAND_METHODS == ("haar",
    "safehair"); HUB_JOBS["hair:safehair"] == {"haar": 1, "fit": 0} (ONE job per run), HUB_JOBS["hair:haar"]
    still {"haar": 3, "fit": 0}; fit_version_for("hair", "safehair") == HAAR_FIT_VERSION.
    _safehair_payload's md5 with stubbed inputs (picture sha "abc", extra_params {}, no beard): 12 hex; the same item
    twice -> equal; waves "straight" -> another; outline "free" -> a third; another picture sha -> a fourth;
    the hairstyle's TEXT is not in it (description changed -> equal).
[6] Hairline pull. B = {cx 0, cz 0, head_d 0.2, top 1.7, landmarks {brow_y 1.5}}: target = 1.5 + 0.25 * (1.7 -
    1.5) = 1.55. Ten strands rooted at (0, 1.60, 0.10) -> the strip's hairline (5th percentile) is 1.60, the gap
    0.05. Weights: wx = 1 - (|x| / 0.07)^2, wy = (1.7 - y) / (1.7 - 1.60), wz = smoothstep(z / (0.3 * 0.2)).
      the ten: wx 1, wy 1, wz 1                     -> y 1.60 - 0.05            = 1.55 (ON the target)
      A (0.035, 1.65, 0.10): wx 0.75, wy 0.5, wz 1  -> y 1.65 - 0.05 * 0.375    = 1.63125
      Bz (0, 1.60, 0.03): wz = smoothstep(0.5) = .5 -> y 1.60 - 0.025           = 1.575
      C (0, 1.70, 0.10): wy 0 (the crown)           -> unchanged 1.70
      D (0.07, 1.60, 0.10): wx 0                    -> unchanged 1.60
    Every point of a strand moves with its root (point 1 of the ten: 1.50 -> 1.45). Returned (hairline before,
    target) == (1.60, 1.55). Roots at 1.50 (below the target): nothing moves, hairline 1.50. No brow landmark:
    (X, None, None).
[7] Scalp cut (_clip_faces) on the triangle (0,0,0) (1,0,0) (0,1,0), area 0.5:
      f = (1, 1, 1)   -> the triangle itself, area 0.5
      f = (1, -1, 1)  -> cut points (0.5, 0, 0) and (0.5, 0.5, 0); kept area 0.5 - 0.125 = 0.375 in 2 triangles
      f = (1, -1, -3) -> cut points (0.5, 0, 0) and (0, 0.25, 0); kept area 0.5 * 0.5 * 0.25 = 0.0625
      f = (-1, -1, -1)-> nothing
    Every kept triangle keeps the winding (normal +z).
[8] hair_strands.strand_mode: a record with method "safehair" -> "haar" (a member of STRAND_MODES — the clients
    learn no third mode); "haar" -> "haar"; "hairdeck" -> "hairdeck".
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = tempfile.mkdtemp(prefix="safehair-smoke-")
from app.core import paths  # noqa: E402

paths.init(os.path.join(TMP, "world"))
paths.init_instance(os.path.join(TMP, "instance"))

import numpy as np  # noqa: E402

FAILED = []


def check(name, got, want):
    ok = got == want
    print(f"  {'OK  ' if ok else 'FAIL'} {name}" + ("" if ok else f": {got!r} — expected {want!r}"))
    if not ok:
        FAILED.append(name)


def close(name, got, want, tol=1e-6):
    ok = bool(np.allclose(np.asarray(got, float), np.asarray(want, float), atol=tol))
    print(f"  {'OK  ' if ok else 'FAIL'} {name}" + ("" if ok else f": {got!r} — expected {want!r}"))
    if not ok:
        FAILED.append(name)


def raises(name, fn, exc, word=""):
    try:
        fn()
    except exc as e:
        check(name, word in str(e), True)
        return
    except Exception as e:  # noqa: BLE001
        check(name, type(e).__name__, exc.__name__)
        return
    check(name, "no exception", exc.__name__)


def part1():
    print("[1] catalog and schema")
    from app.core import config_schema
    from app.imagegen import occasions as occ

    def kind(cat):
        return {"media": "mesh", "category": cat, "ref_slot_count": 1}
    fits = occ.backend_fits
    check("hair_strands_image + img2strands", fits("hair_strands_image", kind("img2strands")), True)
    check("hair_strands_image refuses the others",
          [fits("hair_strands_image", kind(c)) for c in ("img2hair", "txt2hair", "img2mesh")], [False] * 3)
    check("img2strands serves nothing else",
          [fits(o, kind("img2strands")) for o in ("hair_mesh", "hair_strands", "mesh_humanoid")], [False] * 3)
    o = occ.get_occasion("hair_strands_image")
    check("occasion", (o["media"], o["category"], o["character_scoped"], o["char_spec_field"], o["requires_chain"]),
          ("mesh", "img2strands", False, "", False))
    check("hint", all(w in o["hint"] for w in ("openai_mesh", "SAFE-Hair", "img2strands")), True)
    fields = {}

    def walk(node):
        if isinstance(node, dict):
            if "category" in node and "_strands_note" in node:
                fields.update(node)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(config_schema.SCHEMA if hasattr(config_schema, "SCHEMA") else vars(config_schema))
    check("img2strands in category choices", "img2strands" in (fields.get("category") or {}).get("choices", []), True)
    notes = [f for f in fields.values() if isinstance(f, dict) and f.get("type") == "note"
             and (f.get("visible_when") or {}).get("category") == "img2strands"]
    check("one img2strands note", len(notes), 1)
    check("the note names SAFE-Hair and the occasion",
          bool(notes) and all(w in notes[0]["text"] for w in ("SAFE-Hair", "hair_strands_image")), True)
    check("world default offers safehair",
          "safehair" in str(config_schema.field_default("base_body", "hairstyle_default_mode") or "")
          or _mode_choices(config_schema), True)


def _mode_choices(config_schema):
    hits = []

    def walk(node):
        if isinstance(node, dict):
            if "hairstyle_default_mode" in node:
                hits.append(node["hairstyle_default_mode"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(vars(config_schema))
    return bool(hits) and "safehair" in hits[0].get("choices", []) and "safehair" in hits[0].get("choice_labels", {})


def part2():
    print("[2] _strand_image_alias_params")
    from app.imagegen.backends.openai_mesh import OpenAIMeshBackend, STRANDS_IMAGE_CATEGORY
    os.environ["SMOKE_SAFEHAIR_MESH_EXTRA_PARAMS"] = json.dumps(
        {"input_refine_iters": 300, "input_curl_gain": 1.3, "input_foo": 1})
    b = OpenAIMeshBackend("SAFE-Hair", "http://gateway.invalid", 0, "SMOKE_SAFEHAIR_MESH_", model="SAFE-Hair")
    b.category = STRANDS_IMAGE_CATEGORY
    b._alias_param_names = {"input_name", "seed", "input_curl_gain", "input_refine", "input_export_mesh",
                            "input_refine_iters"}
    req = {"mesh_name": "demo_safehair", "seed": 2,
           "alias_params": {"input_curl_gain": 0.0, "input_refine": False, "input_export_mesh": False,
                            "input_bogus": 1, "seed": 9, "input_name": "x"}}
    want = {"input_name": "demo_safehair", "seed": 2, "input_refine_iters": 300, "input_curl_gain": 0.0,
            "input_refine": False, "input_export_mesh": False}
    check("declared", b._strand_image_alias_params(req), want)
    check("category constant", STRANDS_IMAGE_CATEGORY, "img2strands")


def part3():
    print("[3] reader")
    from app.core import strand_file as sf
    pts = np.zeros((3, 4, 3), np.float32)
    for i in range(3):
        for j in range(4):
            pts[i, j] = (10 * i, 1700 - 100 * j, 5)
    info = {"version": "qm-safehair-1", "strands": 3, "points_per_strand": 4, "units_native": "mm",
            "hair_color_srgb": "a05a2c"}

    def job(name, info_, extra=None):
        d = Path(TMP) / name
        d.mkdir()
        np.savez(d / "demo.npz", points=pts, colors=np.zeros((3, 3), np.float32))
        (d / "info.json").write_text(json.dumps(info_), encoding="utf-8")
        if extra:
            np.savez(d / extra, points=pts)
        return d
    d = job("a", info)
    named = sf.name_headless_strands(d)
    check("named", named.name if named else None, "demo_strands.npz")
    check("named once", sf.name_headless_strands(d), None)
    j = sf.read_strand_job(d)
    check("shape / dtype", (j["strands"].shape, str(j["strands"].dtype)), ((3, 4, 3), "float32"))
    close("metres", j["strands"][2, 3], (0.02, 1.4, 0.005))
    check("no head / generator", (j["head_V"], j["head_F"], j["generator"]), (None, None, "safehair"))
    d = job("b", {**info, "strands": 4})
    sf.name_headless_strands(d)
    raises("info strands mismatch", lambda: sf.read_strand_job(d), sf.StrandFileError, "strands")
    d = job("c", {**info, "units_native": "furlong"})
    sf.name_headless_strands(d)
    raises("unknown unit", lambda: sf.read_strand_job(d), sf.StrandFileError, "units_native")
    d = job("d", info, extra="other.npz")
    raises("two npz", lambda: sf.name_headless_strands(d), sf.StrandFileError, "several")
    check("no version = haar", sf.generator_of({"strands": 3}), "haar")


def part4():
    print("[4] options")
    from app.core import garment_hair as gh
    check("defaults", gh.safehair_options({}), {"safehair_waves": "picture", "safehair_outline": "picture"})
    check("unknown reads default", gh.safehair_options({"garment": {"safehair_waves": "curly"}})["safehair_waves"],
          "picture")
    check("default params", gh.safehair_alias_params(None),
          {"input_curl_gain": 1.3, "input_refine": True, "input_export_mesh": False})
    check("straight + free", gh.safehair_alias_params(
        {"garment": {"safehair_waves": "straight", "safehair_outline": "free"}}),
        {"input_curl_gain": 0.0, "input_refine": False, "input_export_mesh": False})
    check("strong", gh.safehair_alias_params({"garment": {"safehair_waves": "strong"}})["input_curl_gain"], 2.5)
    raises("bad waves refused", lambda: gh.set_hairstyle_settings("Demo", "hair_demo", {"safehair_waves": "curly"}),
           ValueError, "safehair_waves")
    check("setting keys", {"safehair_waves", "safehair_outline"} <= set(gh.SETTING_KEYS), True)
    check("modes", (gh.HAIR_MODES, gh.BUILT_MODES, gh.FITTED_MODES, gh.STRAND_MODES),
          (("hairdeck", "haar", "safehair", "body"), ("hairdeck", "haar", "safehair", "body"),
           ("hairdeck", "haar", "safehair"), ("haar", "safehair")))


def part5():
    print("[5] store")
    from app.core import base_body, garment_beard, garment_fit, garment_haar, garments, model_refs
    from app.core import garment_store as gs
    check("steps", gs.steps_for("hair", "safehair"), ("haar", "fit"))
    check("strand methods", gs.STRAND_METHODS, ("haar", "safehair"))
    check("hub jobs", (garments.HUB_JOBS["hair:safehair"], garments.HUB_JOBS["hair:haar"]),
          ({"haar": 1, "fit": 0}, {"haar": 3, "fit": 0}))
    check("fit version", garment_fit.fit_version_for("hair", "safehair"), garment_haar.HAAR_FIT_VERSION)
    sha = {"v": "abc"}
    model_refs.current_profile_image = lambda *_a, **_k: Path("/nonexistent/profile.png")
    base_body.file_sha256 = lambda _p: sha["v"]
    gs.strands_image_backend_params = lambda _c: {}
    garment_beard.hsig_inputs = lambda *_a, **_k: {}

    def sig(**garment):
        return gs._md5(gs._safehair_payload("Demo", {"id": "hair_demo", "garment": {"mesh_mode": "safehair", **garment}},
                                            {}))
    base = sig()
    check("12 hex", (len(base), all(c in "0123456789abcdef" for c in base)), (12, True))
    check("stable", sig(), base)
    straight, free = sig(safehair_waves="straight"), sig(safehair_outline="free")
    check("options are in it", len({base, straight, free}), 3)
    check("the text is not", sig(description="a long braid"), base)
    sha["v"] = "def"
    check("the picture is", sig() not in (base, straight, free), True)


def part6():
    print("[6] hairline pull")
    from app.core import strand_register as sr
    B = {"cx": 0.0, "cz": 0.0, "head_d": 0.2, "top": 1.7, "landmarks": {"brow_y": 1.5}}

    def strands(roots):
        X = np.zeros((len(roots), 2, 3))
        X[:, 0] = roots
        X[:, 1] = np.asarray(roots) - (0, 0.10, 0)
        return X
    roots = [(0, 1.60, 0.10)] * 10 + [(0.035, 1.65, 0.10), (0, 1.60, 0.03), (0, 1.70, 0.10), (0.07, 1.60, 0.10)]
    X = strands(roots)
    out, hl0, target = sr.pull_hairline(X, B)
    close("hairline before / target", (hl0, target), (1.60, 1.55))
    close("the ten land on the target", out[:10, 0, 1], [1.55] * 10)
    close("their strands move along", out[:10, 1, 1], [1.45] * 10)
    close("A", out[10, 0, 1], 1.63125)
    close("Bz (half way to the front)", out[11, 0, 1], 1.575)
    close("C (crown) stays", out[12, 0, 1], 1.70)
    close("D (the side) stays", out[13, 0, 1], 1.60)
    close("x and z never move", out[:, :, [0, 2]], X[:, :, [0, 2]])
    check("input untouched", float(X[0, 0, 1]), 1.60)
    low = strands([(0, 1.50, 0.10)] * 10)
    out, hl0, target = sr.pull_hairline(low, B)
    close("never up", (out[:, 0, 1].max(), hl0), (1.50, 1.50))
    out, hl0, target = sr.pull_hairline(X, {**B, "landmarks": {}})
    check("no landmark", (out is X, hl0, target), (True, None, None))


def part7():
    print("[7] scalp cut")
    from app.core.garment_haar import _clip_faces
    P = np.array([(0.0, 0, 0), (1, 0, 0), (0, 1, 0)])
    F = np.array([(0, 1, 2)])

    def area_normals(P2, F2):
        n = np.cross(P2[F2[:, 1]] - P2[F2[:, 0]], P2[F2[:, 2]] - P2[F2[:, 0]])
        return float(np.linalg.norm(n, axis=1).sum() / 2), bool((n[:, 2] > 0).all())
    P2, F2 = _clip_faces(P, F, np.array([1.0, 1, 1]))
    check("all inside", (len(F2), area_normals(P2, F2)), (1, (0.5, True)))
    P2, F2 = _clip_faces(P, F, np.array([1.0, -1, 1]))
    check("one outside: two triangles", len(F2), 2)
    close("one outside: area / winding", area_normals(P2, F2), (0.375, True))
    close("one outside: cut points", sorted(map(tuple, P2[3:])), [(0.5, 0, 0), (0.5, 0.5, 0)])
    P2, F2 = _clip_faces(P, F, np.array([1.0, -1, -3]))
    close("one inside: area / winding", area_normals(P2, F2), (0.0625, True))
    close("one inside: cut points", sorted(map(tuple, P2[3:])), [(0, 0.25, 0), (0.5, 0, 0)])
    P2, F2 = _clip_faces(P, F, np.array([-1.0, -1, -1]))
    check("all outside", len(F2), 0)


def part8():
    print("[8] strand mode")
    from app.core import hair_strands
    check("modes", [hair_strands.strand_mode({"method": m}) for m in ("safehair", "haar", "hairdeck")],
          ["haar", "haar", "hairdeck"])
    check("a strand mode", hair_strands.strand_mode({"method": "safehair"}) in hair_strands.STRAND_MODES, True)


def main():
    for part in (part1, part2, part3, part4, part5, part6, part7, part8):
        part()
    if FAILED:
        print(f"\nFAIL: {len(FAILED)} failure(s): {FAILED}")
        return 1
    print("\nPASS: SAFE-Hair mode — catalog, alias params, reader, options, fingerprint, hairline, scalp cut")
    return 0


if __name__ == "__main__":
    sys.exit(main())
