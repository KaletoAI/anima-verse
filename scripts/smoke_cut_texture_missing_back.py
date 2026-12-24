#!/usr/bin/env python3
"""Smoke: accepting the front cut-texture answer while the back job was never made leaves the piece due (not failed),
answers the Build's recorded failure, and only offers Dismiss where ``dismiss_failure`` can clear the problem.

Usage:
    ./.venv/bin/python scripts/smoke_cut_texture_missing_back.py

Throwaway STORAGE_DIR / INSTANCE_DIR, no world DB, no hub, no Blender, no server, no network (every socket connect is
counted and must stay 0). The code under test is the real ``garment_cut_texture`` (``generate``, ``recompose``,
``only_not_made``, ``build_state``, ``job_plan``, ``run_for_build``) and the real ``figure_build`` (``plan``,
``figure_info``, ``answer_piece_failure``, ``dismiss_failure``, ``_with_cached_failures``, ``_build_problem``).

Fixture: "Tilda" wears "shirt" ("Cream Blouse", template "top", ``texture`` "cut", ``sleeve_print`` "plain",
``back_job`` "render" so the back job is never plain-skipped). Ready cut ``isl000`` on a 400 x 400 atlas
(``px_per_cm`` 10.0): ``front`` [20..200]^2 (181 x 181 = 32761 px) and ``back`` x [220..380] x y [20..200].
Item picture 1200 x 1200 (>= ``MIN_ITEM_SIDE`` 1024 -> 0 upscales), fabric colour A = (120, 60, 30); back view
800 x 800 on disk (0 back-view jobs). A rejected render leaves a 60 x 60 white hole [80..139]^2 inside the template's
outer box so registration keeps the 1:1 box while ``coverage`` = (32761 - 3600) / 32761 = 0.8901 < 0.97.

Expected, derived by hand:

[1] Front rejected, then accepted while back is ``NOT_MADE``:
    - ``generate`` with a hole in ``front``: ``front`` is rejected on both attempts (2 front renders, 0 back renders),
      ``back`` is ``skipped`` with ``SKIPPED`` ("Not run — the job before it did not pass"). ``only_not_made`` is
      False; ``build_state`` is ``"failed"`` (``retry`` "round": judged on the current routing chain, so a manual Build renders
      the next round with a new seed); ``figure_info``
      reports ``status == "failed"``, ``problem["step"] == "cut_texture"``, ``problem["dismissable"] == False``, and
      ``worn[0]["template"]["cut_build"]["state"] == "failed"``.
    - After a Build also recorded ``failed["cut_texture"]`` for ``shirt`` in ``figure_build._last``, the user accepts
      the front answer (``recompose("Tilda", "shirt", accept="front", apply_after=False)``):
      * ``recompose`` marks ``front`` ``ready`` + ``accepted: True``, marks ``back`` ``skipped`` / ``NOT_MADE``, writes
        the record as ``state: "rejected"`` ("Back: Not made yet — …"), and calls
        ``figure_build.answer_piece_failure("Tilda", "shirt", ("cut_texture",))`` -> ``state("Tilda")["failed"] == {}``.
      * ``only_not_made`` is True -> ``build_state`` is ``"due"`` with ``jobs == 1`` (0 back_view + 0 upscale +
        0 reused front + 1 back = 1) and ``max == 2`` (1 + 1 * (CUT_ATTEMPTS - 1) = 2), ``estimate == False``.
      * ``figure_build.plan("Tilda")`` lists ``[("cut_texture", "shirt", 1), ("assemble", 0)]`` with ``failed == ""``
        (runnable in automatic Builds too).
      * ``figure_build.figure_info("Tilda")`` reports ``status == "changes"``, ``problem is None``, and the worn row's
        ``template["cut_build"]`` has ``state == "due"`` (not ``"failed"``) and ``jobs == 1``.
    - ``run_for_build("Tilda", "shirt", explicit=False)`` with a clean back render: renders ONLY ``["back"]`` (1 render
      call; ``front`` is not re-rendered), keeps ``front["accepted"] == True``, composes the atlas (``state == "ready"``),
      and ``build_state`` becomes ``"done"``.

[2] A record whose back was refused by a check stays failed:
    - Re-running ``generate(only="back")`` with a hole in ``back`` keeps ``front`` ``ready`` + ``accepted`` and marks
      ``back`` ``state == "rejected"`` (coverage < 0.97). ``only_not_made`` is False (also False for ``{}`` and for a
      record without ``jobs``); ``build_state`` is ``"failed"``; ``figure_info`` shows the ``cut_texture`` problem and
      ``cut_build["state"] == "failed"``.

[3] ``answer_piece_failure`` for ``"cut_texture"`` and ``"template"``:
    - ``_last["Tilda"]["failed"]["cut_texture"]`` with two items (``shirt`` and ``trousers``) plus an unrelated
      ``pieces`` failure on ``boots``: ``answer_piece_failure("Tilda", "shirt", ("cut_texture",))`` returns True,
      removes ``shirt``, keeps ``trousers`` on ``cut_texture`` and ``boots`` on ``pieces``; a second call for ``shirt``
      returns False; answering ``trousers`` drops ``cut_texture``.
    - ``_last["Tilda"]["failed"]["template"]`` with ``shirt`` (``failure`` F_A) and ``trousers`` (``failures["trousers"]``
      F_B): ``answer_piece_failure("Tilda", "shirt", ("template",))`` removes ``shirt`` and promotes ``trousers`` with
      its structured ``failure == F_B``.

[4] ``dismissable`` in ``figure_info``:
    - Cached-only failure (``Step.failed`` set from the refused back record, ``_last["failed"] == {}``):
      ``problem["dismissable"] == False``.
    - Stored-record failure ALSO recorded in ``_last["failed"]["cut_texture"]``: ``problem["dismissable"] == False``
      and ``info["build"]["failed"]["cut_texture"]["dismissable"] == False`` on both a cold call and a memo hit
      (``state("Tilda")["failed"]`` keeps its unannotated shape without ``dismissable``).
    - Mixed: the last run failed pieces A and B and only B is re-derived from a stored record: dismissable True;
      B alone in the last run: False.
    - ``_last["failed"]``-only failure (``cut_texture`` transient error while ``build_state`` is ``"due"``, or
      ``shape``): ``problem["dismissable"] == True`` and ``info["build"]["failed"][step]["dismissable"] == True``;
      ``dismiss_failure`` drops it and ``problem`` becomes None.
    - ``assemble`` and ``plain_body`` cached failures: ``problem["dismissable"] == True``.
"""
import io
import json
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILS: list[str] = []
CONNECTS: list[tuple] = []


def check(label: str, got, want) -> None:
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}"[:320] + ("" if ok else f" — expected {want!r}"[:320]))
    if not ok:
        FAILS.append(label)


def _no_connect(*a, **k):
    CONNECTS.append(a)
    raise OSError("network disabled in this smoke")


socket.create_connection = _no_connect

CHAR = "Tilda"
ITEM = "shirt"
OTHER = "trousers"
A = (120, 60, 30)
PARAMS = {"kind": "top", "texture": "cut", "sleeve_print": "plain", "back_job": "render"}


def _isl(name: str, x0: int, y0: int, x1: int, y1: int) -> dict:
    return {
        "name": name,
        "verts_px": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
        "tris": [[0, 1, 2], [0, 2, 3]],
        "bbox_px": [x0, y0, x1, y1],
    }


PAYLOAD = {
    "atlas_px": 400,
    "px_per_cm": 10.0,
    "seams": [],
    "islands": [_isl("front", 20, 20, 200, 200), _isl("back", 220, 20, 380, 200)],
}


def install(tmp: Path):
    from app.core import base_body, figure, figure_build as fb, garment_cut_texture as gct
    from app.core import garment_refit, garment_template as gt, garment_template_cut as gtc, model_refs
    from app.core.figure import Figure
    from app.imagegen import base as imagebase, routing
    from app.models import character as character_model, inventory

    character_model.get_character_dir(CHAR, create=True)
    islands_path = tmp / "islands.json"
    islands_path.write_text(json.dumps(PAYLOAD), encoding="utf-8")

    item_png = tmp / "item.png"
    im = Image.new("RGBA", (1200, 1200), (0, 0, 0, 0))
    im.paste((*A, 255), (200, 200, 1000, 1000))
    im.save(item_png)

    back_png = tmp / "back_view.png"
    bv = Image.new("RGBA", (800, 800), (0, 0, 0, 0))
    bv.paste((*A, 255), (100, 100, 700, 700))
    bv.save(back_png)

    items = {
        ITEM: {
            "id": ITEM,
            "name": "Cream Blouse",
            "category": "outfit_piece",
            "prompt_fragment": "",
            "outfit_piece": {"slots": ["top"], "mesh_mode": "template", "template": {"params": dict(PARAMS), "source": "user"}},
        },
        OTHER: {
            "id": OTHER,
            "name": "Wool Trousers",
            "category": "outfit_piece",
            "prompt_fragment": "",
            "outfit_piece": {"slots": ["bottom"], "mesh_mode": "template", "template": {"params": dict(PARAMS), "source": "user"}},
        },
    }
    prof = {"model_pipeline": "base_body", "equipped_pieces": {"top": ITEM}, "equipped_items": []}

    inventory.get_item = lambda iid, **_kw: dict(items[iid]) if iid in items else None
    inventory.get_item_image_path = lambda iid: str(item_png)
    gt.params_of = lambda item: dict(PARAMS) if item else None
    gt.stored_of = lambda item: dict(PARAMS) if item else None
    gt.drape_state = lambda c, i, **_kw: {
        "state": "ready",
        "reason": "",
        "tsig": "tsig00000001",
        "record": {"created_at": "2026-12-10T10:00:00Z", "metrics": {"drape": {"cpu_s": 12.0}, "bake": {"coverage": 0.99}}},
    }

    cut_ready = {
        "state": "ready",
        "reason": "",
        "cut_sig": "cutsig000001",
        "islands_sha": "isl000",
        "islands_path": islands_path,
        "cut_at": "2026-12-10T10:00:00Z",
        "wall_s": 1.0,
    }
    gtc.cut_key = lambda c, i, profile=None, item=None: {"sig": "cutsig000001", "reason": ""}
    gtc.state = lambda c, i, key=None: dict(cut_ready)
    gtc.ensure = lambda c, i, timeout_s=0, **k: dict(cut_ready)
    gtc.schedule = lambda c, i: None

    gct.cut_dir = lambda c: tmp / "cut"
    gct.back_view = lambda c, i: back_png
    gct._item_matte = lambda: None
    gct.piece_name = lambda iid: items.get(iid, {}).get("name", iid)

    imagebase.media_generation_enabled = lambda: True
    routing.chain_for = lambda occ: [("FakeCut", "routing", 0)]

    fig = Figure(signature="sig1", bsig="b1", shape="b1", texture="tex1", in_body=(), own=(ITEM,),
                 pieces={"top": ITEM}, template=(ITEM,))
    base_body.is_base_pipeline = lambda c, profile=None: True
    base_body.current_base = lambda c, profile=None: ("b1", "basesha")
    base_body.base_refresh_plan = lambda c, profile=None, missing=False: {}
    base_body.dressed_view_jobs = lambda: 0
    base_body.shape_view_state = lambda c: {"running": False, "views": {}}
    figure._delivered = lambda c, profile=None, **k: (fig, fig)
    figure._pending = lambda c, w, d, p: []
    figure.is_plain = lambda shape: True
    fb._profile_of = lambda c, p: dict(p or prof)
    fb._read_profile = lambda c: dict(prof)
    fb.on_pipeline = lambda c, profile=None: True
    fb.auto_build_on = lambda c, profile=None: True
    model_refs.is_humanoid = lambda c, profile=None: True
    fb._mesh_repair_due = lambda c, b: False
    fb._tip_smoothing_due = lambda c, b: False
    fb._views_missing = lambda c, d, s: False
    fb._assemble_held = lambda c, s, d: None
    fb._collision_due = lambda c: False
    fb._model_figure = lambda c, s: fig
    fb._served_url = lambda c: "/characters/Tilda/model3d/file?v=1"
    fb._served_built_at = lambda c: "2026-12-10T10:00:00Z"
    fb._served_foot_pose = lambda c: None
    fb._served_state = lambda c, profile=None: {"light": "green", "state": "complete", "reason": "", "pieces": "",
                                                "notes": [], "missing": []}
    fb._plain_jobs = lambda c, b: {"view": 1, "front": 1, "front_full_body": 1, "model": 1, "after_front": 4,
                                   "model_followup": None}
    fb._full_body_note = lambda c, p: None
    fb._outfit_name = lambda c, pieces: ""
    garment_refit.work_count = lambda c, profile=None: 0
    return fig


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="smoke-cut-missing-back-"))
    try:
        os.environ["STORAGE_DIR"] = str(root / "world")
        os.environ["INSTANCE_DIR"] = str(root / "instance")
        from app.core import paths
        paths.init(root / "world")
        paths.init_instance(root / "instance")

        from app.core import figure, figure_build as fb, garment_cut_texture as gct

        install(root)

        renders: list[str] = []
        hole_jobs: set[str] = set()

        class Backend:
            name = "FakeCut"
            extra_params = {}

        def routed(item_id, side, prompt_for, template_png, ref_png, seed, character_name=""):
            renders.append(side)
            with Image.open(template_png) as t:
                arr = np.asarray(t.convert("RGB")).copy()
            mask = (255 - arr.astype(int)).max(-1) > 24
            arr[mask] = A
            if side in hole_jobs:
                # 60 x 60 white hole well inside the painted island so outer bbox stays 1:1 and coverage < 0.97
                ys, xs = np.where(mask)
                cy, cx = int((ys.min() + ys.max()) // 2), int((xs.min() + xs.max()) // 2)
                arr[cy - 30:cy + 30, cx - 30:cx + 30] = 255
            buf = io.BytesIO()
            Image.fromarray(arr).save(buf, format="PNG")
            return buf.getvalue(), Backend(), None, "ordinal", prompt_for("ordinal")

        gct._routed_render = routed

        # --- [1] Front rejected -> accepted while back was never made ------------------------------------------------
        print("[1] Front accepted with back NOT_MADE -> due (1 job), no problem, Build renders only back")
        hole_jobs.add("front")
        rec = gct.generate(CHAR, ITEM, apply_after=False)
        check("[1] front rejected on 2 attempts, back skipped behind it",
              (renders, rec["state"], rec["jobs"]["front"]["state"], rec["jobs"]["back"]["state"],
               rec["jobs"]["back"]["reason"]),
              (["front", "front"], "rejected", "rejected", "skipped", gct.SKIPPED))
        check("[1] only_not_made False while front is rejected", gct.only_not_made(rec), False)
        st = gct.build_state(CHAR, ITEM)
        check("[1] build_state before accept -> failed (next round)", (st["state"], st["retry"]), ("failed", "round"))
        info_before = fb.figure_info(CHAR)
        check("[1] figure_info before accept -> failed problem on cut_texture, not dismissable",
              (info_before["status"], info_before["problem"]["step"], info_before["problem"]["dismissable"],
               info_before["worn"][0]["template"]["cut_build"]["state"]),
              ("failed", "cut_texture", False, "failed"))

        # Record a last-Build cut_texture failure as well, then accept front through recompose.
        with fb._lock:
            fb._last[CHAR] = {
                "failed": {"cut_texture": {"error": rec["reason"], "item_id": ITEM}},
                "skipped": ["assemble"],
                "reason": "manual",
                "finished_at": "2026-12-10T10:01:00Z",
                "superseded": None,
                "paused": None,
            }

        renders.clear()
        accepted = gct.recompose(CHAR, ITEM, accept="front", apply_after=False)
        check("[1] recompose spends 0 renders, front ready+accepted, back skipped/NOT_MADE",
              (renders, accepted["state"], accepted["jobs"]["front"]["state"],
               bool(accepted["jobs"]["front"].get("accepted")),
               accepted["jobs"]["back"]["state"], accepted["jobs"]["back"]["reason"]),
              ([], "rejected", "ready", True, "skipped", gct.NOT_MADE))
        check("[1] recompose(accept=...) answered _last cut_texture failure", fb.state(CHAR)["failed"], {})
        check("[1] only_not_made True after front accepted", gct.only_not_made(accepted), True)

        st_due = gct.build_state(CHAR, ITEM)
        check("[1] build_state -> due, 1 job (max 2), not estimate",
              (st_due["state"], st_due["jobs"], st_due["max"], st_due["estimate"]),
              ("due", 1, 2, False))

        steps = fb.plan(CHAR)
        check("[1] plan -> cut_texture (1 job, not failed) + assemble",
              [(s.name, s.item_id, s.jobs, s.failed) for s in steps],
              [("cut_texture", ITEM, 1, ""), ("assemble", "", 0, "")])
        check("[1] runnable in automatic Build too", len(fb._runnable(steps, False)), 2)

        info_after = fb.figure_info(CHAR)
        cut_row = info_after["worn"][0]["template"]["cut_build"]
        check("[1] figure_info after accept -> status changes, problem None, cut_build due (1 job)",
              (info_after["status"], info_after["problem"], info_after["worn"][0]["state"],
               cut_row["state"], cut_row["jobs"]),
              ("changes", None, "ready", "due", 1))

        # Run the Build's cut-texture step: it must render ONLY back and keep the accepted front.
        hole_jobs.clear()
        renders.clear()
        res = gct.run_for_build(CHAR, ITEM, explicit=False)
        check("[1] run_for_build renders only back and finishes ready",
              (res["ok"], res["state"], renders, bool(res["record"]["jobs"]["front"].get("accepted")),
               res["record"]["jobs"]["back"]["state"]),
              (True, "done", ["back"], True, "ready"))
        check("[1] build_state after Build -> done", gct.build_state(CHAR, ITEM)["state"], "done")

        # --- [2] A record whose back was refused by a check stays failed ---------------------------------------------
        print("[2] Back refused by a check -> still failed")
        hole_jobs.add("back")
        renders.clear()
        refused_back = gct.generate(CHAR, ITEM, only="back", apply_after=False)
        check("[2] back refused on 2 attempts, front kept accepted",
              (renders, refused_back["state"], refused_back["jobs"]["front"]["state"],
               bool(refused_back["jobs"]["front"].get("accepted")), refused_back["jobs"]["back"]["state"]),
              (["back", "back"], "rejected", "ready", True, "rejected"))
        check("[2] only_not_made False on refused back and degenerate records",
              (gct.only_not_made(refused_back), gct.only_not_made({}),
               gct.only_not_made({"state": "rejected", "reason": "Back: coverage 0.65 < 0.97"})),
              (False, False, False))
        st_failed = gct.build_state(CHAR, ITEM)
        check("[2] build_state -> failed", st_failed["state"], "failed")
        info_failed = fb.figure_info(CHAR)
        check("[2] figure_info -> failed problem on cut_texture, cut_build failed",
              (info_failed["status"], info_failed["problem"]["step"],
               info_failed["worn"][0]["template"]["cut_build"]["state"]),
              ("failed", "cut_texture", "failed"))

        # --- [3] answer_piece_failure for cut_texture and template ---------------------------------------------------
        print("[3] answer_piece_failure")
        with fb._lock:
            fb._last[CHAR] = {
                "failed": {
                    "cut_texture": {
                        "error": "Front: coverage 0.89",
                        "item_id": ITEM,
                        "items": {ITEM: "Front: coverage 0.89", OTHER: "Back: coverage 0.75"},
                    },
                    "pieces": {"error": "fit — deep_push_share 0.15 > 0.12", "item_id": "boots"},
                },
                "skipped": [],
                "reason": "manual",
                "finished_at": "2026-12-10T10:05:00Z",
                "superseded": None,
                "paused": None,
            }
        check("[3] answer cut_texture for shirt -> True", fb.answer_piece_failure(CHAR, ITEM, ("cut_texture",)), True)
        check("[3] trousers stays on cut_texture, boots stays on pieces",
              fb.state(CHAR)["failed"],
              {
                  "cut_texture": {"error": "Back: coverage 0.75", "item_id": OTHER},
                  "pieces": {"error": "fit — deep_push_share 0.15 > 0.12", "item_id": "boots"},
              })
        check("[3] repeat answer for shirt -> False", fb.answer_piece_failure(CHAR, ITEM, ("cut_texture",)), False)
        check("[3] answer cut_texture for trousers -> True", fb.answer_piece_failure(CHAR, OTHER, ("cut_texture",)), True)
        check("[3] cut_texture gone, pieces untouched",
              fb.state(CHAR)["failed"],
              {"pieces": {"error": "fit — deep_push_share 0.15 > 0.12", "item_id": "boots"}})

        fail_a = {"outcome": "rejected", "lines": [], "rows": [], "log_tail": "", "error": "stretch 1.4 > 1.2"}
        fail_b = {"outcome": "rejected", "lines": [], "rows": [], "log_tail": "", "error": "coverage 0.6 < 0.8"}
        with fb._lock:
            fb._last[CHAR]["failed"] = {
                "template": {
                    "error": "stretch 1.4 > 1.2",
                    "item_id": ITEM,
                    "failure": fail_a,
                    "items": {ITEM: "stretch 1.4 > 1.2", OTHER: "coverage 0.6 < 0.8"},
                    "failures": {OTHER: fail_b},
                }
            }
        check("[3] answer template for shirt -> True", fb.answer_piece_failure(CHAR, ITEM, ("template",)), True)
        check("[3] trousers promoted with its structured failure",
              fb.state(CHAR)["failed"],
              {"template": {"error": "coverage 0.6 < 0.8", "item_id": OTHER, "failure": fail_b}})
        check("[3] answer template for trousers -> True", fb.answer_piece_failure(CHAR, OTHER, ("template",)), True)
        check("[3] template gone", fb.state(CHAR)["failed"], {})

        # --- [4] dismissable in figure_info --------------------------------------------------------------------------
        print("[4] dismissable in figure_info")
        # Refused back record is still on disk (Step.failed non-empty): cached-only failure -> dismissable False.
        figure.invalidate()
        info_cached = fb.figure_info(CHAR)
        check("[4] cached-only failure -> problem dismissable False",
              (info_cached["problem"]["step"], info_cached["problem"]["dismissable"]),
              ("cut_texture", False))

        # Same stored-record failure ALSO in _last["failed"] -> still dismissable False (even on memo hit).
        with fb._lock:
            fb._last[CHAR]["failed"] = {"cut_texture": {"error": refused_back["reason"], "item_id": ITEM}}
        figure.invalidate()
        info_both_cold = fb.figure_info(CHAR)
        info_both_hit = fb.figure_info(CHAR)
        check("[4] stored record + _last -> dismissable False (cold + memo hit)",
              (info_both_cold["problem"]["dismissable"],
               info_both_cold["build"]["failed"]["cut_texture"]["dismissable"],
               info_both_hit["problem"]["dismissable"],
               info_both_hit["build"]["failed"]["cut_texture"]["dismissable"],
               "dismissable" in fb.state(CHAR)["failed"]["cut_texture"]),
              (False, False, False, False, False))

        # Accept the back answer too -> cut_texture is done (no Step.failed); a _last-only failure is dismissable True.
        gct.recompose(CHAR, ITEM, accept="back", apply_after=False)
        with fb._lock:
            fb._last[CHAR]["failed"] = {"shape": {"error": "backend busy", "item_id": ""}}
        figure.invalidate()
        info_last = fb.figure_info(CHAR)
        check("[4] _last-only failure -> dismissable True",
              (info_last["problem"]["step"], info_last["problem"]["dismissable"],
               info_last["build"]["failed"]["shape"]["dismissable"]),
              ("shape", True, True))
        check("[4] dismiss_failure clears _last-only failure", fb.dismiss_failure(CHAR, "shape"), True)
        check("[4] problem gone after dismiss", fb.figure_info(CHAR)["problem"], None)

        # assemble and plain_body remain dismissable even when Step.failed is set.
        steps_special = [
            fb.Step("plain_body", "Plain body — failed — Retry", 1, failed="front refused"),
            fb.Step("assemble", "Assemble the figure — failed — Retry", 0, failed="missing mesh"),
        ]
        cached_special = fb._with_cached_failures({}, steps_special)
        prob_plain = fb._build_problem(CHAR, [steps_special[0]], {"plain_body": cached_special["plain_body"]}, None)
        prob_asm = fb._build_problem(CHAR, [steps_special[1]], {"assemble": cached_special["assemble"]}, None)
        check("[4] plain_body and assemble cached failures stay dismissable True",
              (cached_special["plain_body"]["dismissable"], cached_special["assemble"]["dismissable"],
               prob_plain["dismissable"], prob_asm["dismissable"]),
              (True, True, True, True))

        # Mixed (review 2026-12-15): the last run failed pieces A and B, only B is re-derived from a stored record ->
        # dismissable True (dismissing drops the last run's entry; B stays listed on its own). Only B in the last run
        # -> False, as before.
        steps_mixed = [fb.Step("cut_texture", "Texture from cut · B — failed — Retry", 0, item_id="B",
                               failed="back refused")]
        mixed_last = {"cut_texture": {"error": "a failed", "item_id": "A", "items": {"A": "a failed", "B": "b"}}}
        only_b = {"cut_texture": {"error": "back refused", "item_id": "B"}}
        check("[4] mixed last-run + stored pieces -> dismissable True; stored piece alone -> False",
              (fb._is_dismissable("cut_texture", mixed_last, steps_mixed),
               fb._is_dismissable("cut_texture", only_b, steps_mixed)),
              (True, False))

        check("no network connects", CONNECTS, [])
    finally:
        shutil.rmtree(root, ignore_errors=True)

    if FAILS:
        print(f"\nFAILED ({len(FAILS)}): {', '.join(FAILS)}")
        return 1
    print("\nALL OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
