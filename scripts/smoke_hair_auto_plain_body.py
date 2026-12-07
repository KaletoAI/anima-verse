#!/usr/bin/env python3
"""Automatic Build of a missing plain body after a hairstyle change (brief 8,
decision E1, 2026-11-28: ``figure_build.plan`` / ``_runnable``,
``garment_hair.wear_estimate``).

Usage:
    ./.venv/bin/python scripts/smoke_hair_auto_plain_body.py

Throwaway storage + instance (``paths.init`` before any world-DB import), a
copy of the ``human`` package, network blocked, every producer stubbed — no
server, no hub, no LLM, no GPU.

Fixture: pipeline humanoid ``Kira`` (``human-roleplay``, female, 30, 168 cm, no
profile picture -> ``front_reference == {"method": "text"}``) with Build
automatically ON (``figure_auto_build`` absent = True). Stored current plain
body for ``h_deck``'s head ``base_head`` = a ``"buzz…"`` key (owner decision
2026-12-07: put-on hair stands on the 3 mm buzz cut; the code names it
``bsig_bald``): all 4 ``BASE_VIEWS`` PNGs + sidecars with the
current ``prompt_fingerprint`` and ``front_reference``, plus ``<bsig_bald>.glb``
+ sidecar recording the front's sha256 -> ``base_refresh_plan(missing=True)``
has ``reason == ""``, ``views == []``, ``model == False``.
Owned hairstyles:
  ``h_deck`` (mode ``hairdeck``, ``"long braided hair"``, worn; chain stubbed
              done -> 0 hub jobs)
  ``h_body`` (mode ``body``,     ``"short black hair"``, unworn; no stored base
              set for ``head == "short black hair"``)

Stubs: ``base_skin.enabled -> False``, ``model3d.mesh_hub_stages -> ["mesh",
"rig"]`` (2 stages), ``garments.run_estimate -> 0 hub jobs``, ``figure_build._run``
records ``(name, reason, automatic)``.

Hand derivation of expected values:
  For a missing plain body (``reason == "missing"``, ``views == ["front",
  "back", "left", "right"]``, ``model == True``), ``base_body.base_rebuild_steps``
  emits 4 view steps x ``BASE_VIEW_JOBS`` (1) + 0 skin steps + 2 model stages
  (``mesh`` 1 + ``rig`` 1) = 4 + 2 = 6 hub jobs, label
  ``"Plain body: views 4 + mesh + rig"``.
  With ``h_deck`` worn now: its buzz-cut plain body is current (0), ``h_deck`` chain is
  done (0), CPU views/assemble cost 0 -> ``due_now == 0``.
  [1] ``wear_estimate("Kira", "h_body")`` (Build automatically ON):
      ``automatic == True``, ``trial`` wants ``head == "short black hair"`` ->
      missing plain body (6 hub jobs, ``manual == ""``) + ``views`` (0) +
      ``assemble`` (0) -> ``hub_jobs == 6``, ``due_now == 0``,
      ``extra == 6 - 0 == 6`` (>= 6).
  [2] ``figure_build.plan("Kira", profile=trial, explicit=False)`` lists
      ``plain_body`` first with ``jobs == 6`` and ``manual == ""``;
      ``figure_build._runnable(steps, False)`` keeps ``plain_body`` (all 3
      steps: ``["plain_body", "views", "assemble"]``).
  [3] With Build automatically OFF (``set_auto_build("Kira", False)``):
      ``wear_estimate("Kira", "h_body")["automatic"] is False`` (still 6 extra
      jobs for the manual Build); after wearing ``h_body`` without requesting,
      ``figure_build.request("Kira", "outfit_change")`` returns ``False`` and
      no Build run starts (``RUNS == []``).
  [4] Old-code proof pinned to ``7f17a52ee`` (branch state before brief 8):
      ``7f17a52ee:app/core/figure_build.py`` loaded as its own module plans
      ``[plain_body]`` alone with ``manual != ""`` for ``(trial,
      explicit=False)``, and ``_runnable(..., False)`` drops it (``[]``).
  [5] Outdated stored bald plain body with ``h_deck`` worn and Build
      automatically ON: front sidecar ``prompt_fingerprint = "older"`` !=
      current ``fp`` -> ``prompts_current`` False -> ``base_prompts_freshness``
      ``STALE`` -> ``base_refresh_plan(missing=True)["reason"] ==
      "older_prompts"``; the current profile's automatic plan lists
      ``plain_body`` (6 jobs) with ``manual == figure.BASE_OUTDATED``, which
      ``_runnable(..., False)`` drops -> ``due_now == 0``; ``trial`` wearing
      ``h_body`` wants ``head == "short black hair"`` (``reason == "missing"``,
      ``manual == ""``) -> ``_runnable(..., False)`` keeps its 6-job
      ``plain_body`` -> ``hub_jobs == 6``, ``extra == 6 - 0 == 6``. Front
      sidecar restored afterwards.
  [6] Cut-texture jobs counted against the TRIAL plain body (brief 11, finding
      1: ``garment_cut_texture.build_state(..., profile=)``,
      ``figure_build._cut_texture_step(..., profile, base_due)``,
      ``hairstyle_delete.delete_estimate``):
      Stored current plain body for head A (``h_body``, ``"short black hair"``)
      plus worn template top ``top_cut`` (``kind == "top"``, ``texture ==
      "cut"``, ``back_job == "render"``; 1024x1024 item picture -> ``upscale ==
      0``, accepted back piece-only view -> ``view == 0``, ``back_plain ==
      False`` via ``back_forced_of`` -> ``back == 1``, ``front == 1`` ->
      ``_estimate_jobs == 2``) and worn non-cut template skirt ``skirt_proj`` (``texture == "projection"``). On
      head A's plain body, both drapes, ``top_cut``'s cut + ready cut-texture
      record + atlas, the figure's copied views and the outfit model are stored
      -> ``build_state(..., "top_cut")["state"] == "done"``, ``due_now == 0``.
      (a) Trial = wear second ``body`` hairstyle ``h_body2`` (``"long auburn
          hair"``, no stored plain body): ``cut_key(..., profile=trial_b)``
          sees no base model (``NO_BASE``), ``rebased == True`` -> ``plan``
          lists ``plain_body`` (6) and ``cut_texture`` for ``top_cut`` (2,
          ``BUILD_LABEL_ESTIMATE``), NO ``cut_texture`` for ``skirt_proj`` ->
          ``wear_estimate(name, "h_body2")`` has ``hub_jobs == 8``,
          ``due_now == 0``, ``extra == 8``.
      (b) While ``h_body2`` is worn (``due_now == 8``), trial = wear ``h_body``
          (head A) again: head A's plain body and ``top_cut``'s cut texture on
          it are stored -> trial plan has NO ``plain_body`` and NO
          ``cut_texture`` step (only ``[views 0, assemble 0]`` or ``[]``, 0 hub
          jobs) -> ``wear_estimate(name, "h_body")`` has ``hub_jobs == 0``,
          ``due_now == 8``, ``extra == 0``.
      (c) ``hairstyle_delete.delete_estimate`` while ``h_body`` is worn and no
          buzz-cut plain body is stored (its base files moved aside): the profile
          without ``h_body`` wants ``h_deck``'s buzz head (owned, missing) ->
          ``delete_estimate(name, "h_body")`` plans ``plain_body`` (6) +
          ``cut_texture`` (2) -> ``hub_jobs == 8``.
      (d) Old-code proof pinned to ``7f17a52ee`` by text:
          ``git show 7f17a52ee:app/core/figure_build.py`` calls
          ``_cut_texture_step(character_name, item_id)`` without ``profile``.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OLD_COMMIT = "7f17a52ee"
FAILS = []
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}" + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


def block_network():
    def refuse(*_a, **_kw):
        raise OSError("network blocked in smoke")

    socket.socket.connect = refuse


def load_old_figure_build() -> types.ModuleType:
    src = subprocess.run(["git", "-C", str(ROOT), "show", f"{OLD_COMMIT}:app/core/figure_build.py"],
                         capture_output=True, text=True, check=True).stdout
    mod = types.ModuleType(f"figure_build_{OLD_COMMIT}")
    mod.__file__ = f"figure_build_{OLD_COMMIT}.py"
    exec(compile(src, mod.__file__, "exec"), mod.__dict__)
    return mod


def main() -> int:
    block_network()
    with tempfile.TemporaryDirectory(prefix="hair-auto-plain-") as tmp:
        root = Path(tmp)
        os.environ["STORAGE_DIR"] = str(root / "world")
        os.environ["INSTANCE_DIR"] = str(root / "instance")
        os.environ["ANIMATION_CLIPS_DIR"] = str(root / "clips")
        os.environ["ANIMATION_RIG_FILE"] = str(root / "reference.fbx")
        from app.core import paths
        paths.init(root / "world")
        paths.init_instance(root / "instance")
        paths.get_config_path().write_text(json.dumps({"packages": {"enabled": "human"}}))
        from app.core import config
        config.load(paths.get_config_path(), instance_path=root / "instance" / "config.json")
        from app.core import db
        db.init_schema()
        shutil.copytree(ROOT / "plugins" / "human", root / "plugins" / "human")
        from app.plugins.loader import discover_packages
        discover_packages(root / "plugins", force=True)

        import app.imagegen.service as image_service
        image_service.get_image_service = lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError("get_image_service must not be called"))

        from app.core import base_body, base_skin, figure, figure_build, garment_hair, garment_store, garments, model3d
        from app.core import model_refs
        from app.core.keyed_lock import keyed_lock
        from app.models import inventory
        from app.models.character import get_character_dir, get_character_profile, save_character_profile

        runs = []
        figure_build._run = lambda c, reason, *, automatic=False: runs.append((c, reason, automatic))
        base_skin.enabled = lambda: False
        model3d.mesh_hub_stages = lambda c, sig: ["mesh", "rig"]
        garments.run_estimate = lambda c, iid, profile=None: {"steps": [], "hub_jobs": 0, "note": ""}
        garments.cached_failure = lambda *_a, **_k: None
        H_deck, H_body = "h_deck", "h_body"
        garment_store.accepted_fit = lambda c, iid, **_k: (
            (root / f"{iid}.glb", {"accepted": True}) if iid == H_deck else None
        )

        name = "Kira"
        check("create Kira", save_character_profile(
            name, {"template": "human-roleplay", "gender": "female", "age": 30, "height": 168}, create_new=True), True)

        for item_id, mode, text in ((H_deck, "hairdeck", "long braided hair"),
                                    (H_body, "body", "short black hair")):
            inventory.add_item(name=text.capitalize(), category="garment", owner=name, item_id=item_id,
                               prompt_fragment=text,
                               garment={"kind": "hair", "slot": "hair", "body_slot": "hair",
                                        "mesh_mode": mode, "description": text},
                               transferable=False, portable=False)
        with keyed_lock("character_profile", name):
            prof = get_character_profile(name)
            prof["equipped_mesh_pieces"] = {"hair": H_deck}
            check("equip H_deck", save_character_profile(name, prof), True)

        # Store a current plain body for H_deck: the buzz cut in its colour (owner decision 2026-12-07; the variable
        # names keep "bald" for the put-on hair's plain body).
        deck_head = base_body.base_head(name)
        check("H_deck's plain body is the buzz cut", deck_head.startswith("buzz"), True)
        bsig_bald = base_body.base_signature(name)
        check("buzz signature == base_identity(head=deck_head)", bsig_bald, base_body.base_identity(name, head=deck_head))
        fp = base_body.prompt_fingerprint(name)
        fref = base_body.front_reference(name)
        refs = model_refs.get_model_refs_dir(name)
        mdir = get_character_dir(name) / "model3d"
        refs.mkdir(parents=True, exist_ok=True)
        mdir.mkdir(parents=True, exist_ok=True)
        for view in base_body.BASE_VIEWS:
            kind = base_body._kind(view)
            (refs / f"{kind}_{bsig_bald}.png").write_bytes(PNG + view.encode())
            (refs / f"{kind}_{bsig_bald}.json").write_text(json.dumps({
                "base_signature": bsig_bald, "base_identity": bsig_bald, "head": deck_head,
                "prompt_fingerprint": fp, "front_reference": fref,
                "created_at": "2026-11-28T10:00:00+00:00",
            }))
        front_sha = base_body.file_sha256(refs / f"tpose_{bsig_bald}.png")
        (mdir / f"{bsig_bald}.glb").write_bytes(b"glb-bald")
        (mdir / f"{bsig_bald}.json").write_text(json.dumps({
            "base": True, "rig": "mixamo", "signature": bsig_bald, "format": "glb",
            "source": "generated", "source_image_sha256": front_sha,
        }))
        figure.invalidate()
        check("stored bald base is current",
              base_body.base_refresh_plan(name, missing=True)["reason"], "")
        check("auto_build_on", figure_build.auto_build_on(name), True)

        print("[1] wear_estimate(Kira, H_body) with Build automatically ON")
        prof = get_character_profile(name)
        trial = {**prof, "equipped_mesh_pieces": {"hair": H_body}}
        refresh_missing = base_body.base_refresh_plan(name, profile=trial, missing=True)
        rebuild_steps = base_body.base_rebuild_steps(name, refresh_missing)
        check("[1] missing base rebuild steps = 4 views + mesh + rig (6)",
              rebuild_steps,
              [("view front", 1), ("view back", 1), ("view left", 1), ("view right", 1), ("mesh", 1), ("rig", 1)])
        est = garment_hair.wear_estimate(name, H_body)
        check("[1] automatic True", est is not None and est["automatic"], True)
        check("[1] hub_jobs, due_now, extra == (6, 0, 6)",
              (est["hub_jobs"], est["due_now"], est["extra"]), (6, 0, 6))

        print("[2] automatic plan for trial wearing H_body")
        steps = figure_build.plan(name, profile=trial, explicit=False)
        check("[2] plain_body first, 6 jobs, manual == ''",
              (steps[0].name, steps[0].jobs, steps[0].manual, steps[0].label),
              ("plain_body", 6, "", "Plain body: views 4 + mesh + rig"))
        check("[2] full automatic plan", [(s.name, s.jobs, s.manual) for s in steps],
              [("plain_body", 6, ""), ("views", 0, ""), ("assemble", 0, "")])
        check("[2] _runnable(..., False) keeps plain_body",
              [s.name for s in figure_build._runnable(steps, False)],
              ["plain_body", "views", "assemble"])

        print("[3] Build automatically OFF")
        check("[3] set_auto_build False", figure_build.set_auto_build(name, False), True)
        est_off = garment_hair.wear_estimate(name, H_body)
        check("[3] automatic False, extra still 6",
              (est_off["automatic"], est_off["extra"]), (False, 6))
        check("[3] wear H_body without request", garment_hair.wear_hairstyle(name, H_body, request=False), True)
        check("[3] request returns False", figure_build.request(name, "outfit_change"), False)
        check("[3] nothing started", runs, [])

        print(f"[4] fails on {OLD_COMMIT}")
        old_fb = load_old_figure_build()
        old_steps = old_fb.plan(name, profile=trial, explicit=False)
        check(f"[4] {OLD_COMMIT}: plan(explicit=False) stopped at manual plain_body",
              ([s.name for s in old_steps], bool(old_steps[0].manual)), (["plain_body"], True))
        check(f"[4] {OLD_COMMIT}: _runnable(..., False) was empty",
              old_fb._runnable(old_steps, False), [])

        print("[5] outdated bald plain body with Build automatically ON")
        check("[5] wear H_deck again", garment_hair.wear_hairstyle(name, H_deck, request=False), True)
        check("[5] set_auto_build True", figure_build.set_auto_build(name, True), True)
        front_meta_path = refs / f"tpose_{bsig_bald}.json"
        saved_front_meta = front_meta_path.read_text(encoding="utf-8")
        try:
            outdated_meta = json.loads(saved_front_meta)
            outdated_meta["prompt_fingerprint"] = "older"
            front_meta_path.write_text(json.dumps(outdated_meta), encoding="utf-8")
            figure.invalidate()
            check("[5] bald base refresh reason == older_prompts",
                  base_body.base_refresh_plan(name, missing=True)["reason"], "older_prompts")
            now_auto = figure_build.plan(name, explicit=False)
            check("[5] now plan holds manual BASE_OUTDATED plain_body",
                  (now_auto[0].name, now_auto[0].jobs, now_auto[0].manual),
                  ("plain_body", 6, figure.BASE_OUTDATED))
            est_outdated = garment_hair.wear_estimate(name, H_body)
            check("[5] wear_estimate ignores non-runnable outdated base in due_now",
                  (est_outdated["automatic"], est_outdated["hub_jobs"], est_outdated["due_now"],
                   est_outdated["extra"]),
                  (True, 6, 0, 6))
        finally:
            front_meta_path.write_text(saved_front_meta, encoding="utf-8")
            figure.invalidate()
        check("[5] bald base restored to current",
              base_body.base_refresh_plan(name, missing=True)["reason"], "")

        print("[6] cut-texture jobs on trial plain body (wear_estimate + delete_estimate)")
        import hashlib
        from io import BytesIO
        import numpy as np
        from PIL import Image
        from app.core import garment_cut_texture as gct
        from app.core import garment_template as gt
        from app.core import garment_template_cut as gtc
        from app.core import garment_template_views as gtv
        from app.core import hairstyle_delete

        H_body2 = "h_body2"
        inventory.add_item(name="Long auburn hair", category="garment", owner=name, item_id=H_body2,
                           prompt_fragment="long auburn hair",
                           garment={"kind": "hair", "slot": "hair", "body_slot": "hair",
                                    "mesh_mode": "body", "description": "long auburn hair"},
                           transferable=False, portable=False)

        top_cut = inventory.add_item(
            name="Silk Top", category="outfit_piece", item_id="top_cut", prompt_fragment="patterned silk top",
            outfit_piece={"slots": ["top"], "outfit_types": ["casual"], "mesh_mode": "template"})["id"]
        skirt_proj = inventory.add_item(
            name="Wool Skirt", category="outfit_piece", item_id="skirt_proj", prompt_fragment="wool skirt",
            outfit_piece={"slots": ["bottom"], "outfit_types": ["casual"], "mesh_mode": "template"})["id"]
        gt.set_params(top_cut, {"kind": "top", "texture": "cut", "back_job": "render"})
        gt.set_params(skirt_proj, {"kind": "skirt", "texture": "projection"})
        top_params = gt.params_of(inventory.get_item(top_cut))
        for iid in (top_cut, skirt_proj):
            idir = inventory._get_item_dir(iid, create=True)
            buf = BytesIO()
            Image.new("RGB", (1024, 1024), (90, 40, 60)).save(buf, format="PNG")
            (idir / "image.png").write_bytes(buf.getvalue())
            inventory.set_item_image(iid, "image.png")
            inventory.add_to_inventory(name, iid)

        # Patterned accepted back piece-only view for top_cut -> view=0, back_plain=False -> _estimate_jobs == 2.
        grid = np.zeros((128, 128, 4), dtype=np.uint8)
        grid[16:112, 16:112, 3] = 255
        grid[16:112:2, 16:112:2, :3] = (220, 40, 40)
        grid[17:112:2, 17:112:2, :3] = (20, 30, 180)
        bpath = gtv.view_path(name, top_cut, "back")
        bpath.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(grid, "RGBA").save(bpath, format="PNG")
        bpath.with_suffix(".json").write_text(json.dumps({"accepted": True, "source": "render"}), encoding="utf-8")
        check("[6] real _estimate_jobs(top_cut) == 2 (0 view + 0 upscale + 1 front + 1 back)",
              (gct.back_plain(name, top_cut), gct._estimate_jobs(name, top_cut)), (False, 2))

        with keyed_lock("character_profile", name):
            prof = get_character_profile(name)
            prof["equipped_mesh_pieces"] = {"hair": H_body}
            prof["equipped_pieces"] = {"top": top_cut, "bottom": skirt_proj}
            check("[6] equip H_body + top_cut + skirt_proj", save_character_profile(name, prof), True)

        # Store current plain body for head A (H_body: "short black hair").
        bsig_a = base_body.base_signature(name)
        fp_a = base_body.prompt_fingerprint(name)
        fref_a = base_body.front_reference(name)
        for view in base_body.BASE_VIEWS:
            kind = base_body._kind(view)
            (refs / f"{kind}_{bsig_a}.png").write_bytes(PNG + b"a-" + view.encode())
            (refs / f"{kind}_{bsig_a}.json").write_text(json.dumps({
                "base_signature": bsig_a, "base_identity": bsig_a,
                "prompt_fingerprint": fp_a, "prompt_rules": base_body.PROMPT_RULES,
                "front_reference": fref_a, "created_at": "2026-11-28T11:00:00+00:00",
            }))
        front_sha_a = base_body.file_sha256(refs / f"tpose_{bsig_a}.png")
        (mdir / f"{bsig_a}.glb").write_bytes(b"glb-head-a")
        (mdir / f"{bsig_a}.json").write_text(json.dumps({
            "base": True, "rig": "mixamo", "signature": bsig_a, "format": "glb",
            "source": "generated", "source_image_sha256": front_sha_a,
        }))
        figure.invalidate()
        sha_a = base_body.base_model_sha256(name, bsig_a)
        check("[6] head A plain body is current", base_body.base_refresh_plan(name, missing=True)["reason"], "")

        # Store ready cut + ready cut-texture record + atlas for top_cut on head A, and ready drapes for both pieces.
        ck_a = gtc.cut_key(name, top_cut)
        cut_sig_a = ck_a["sig"]
        check("[6] cut_key on head A has sig", bool(cut_sig_a), True)
        islands_obj = {"islands": [{"name": "front"}, {"name": "back"}]}
        islands_raw = json.dumps(islands_obj).encode("utf-8")
        islands_sha = hashlib.sha256(islands_raw).hexdigest()
        gtc.islands_file(name, top_cut, cut_sig_a).parent.mkdir(parents=True, exist_ok=True)
        gtc.islands_file(name, top_cut, cut_sig_a).write_bytes(islands_raw)
        gtc.record_file(name, top_cut, cut_sig_a).write_text(json.dumps({
            "state": "ready", "islands": {"sha256": islands_sha}, "marks": False,
        }), encoding="utf-8")
        csig_a = gct.csig_for(name, top_cut, islands_sha, islands_obj)
        atlas_a = gct.atlas_path(name, top_cut, csig_a)
        atlas_a.parent.mkdir(parents=True, exist_ok=True)
        atlas_a.write_bytes(PNG)
        atlas_a.with_name(f"{top_cut}_{csig_a}.json").write_text(json.dumps({
            "state": "ready", "sleeve_print": top_params["sleeve_print"],
        }), encoding="utf-8")
        check("[6] top_cut build_state on head A == done", gct.build_state(name, top_cut)["state"], gct.BUILD_DONE)

        sets_a = figure.worn_sets(name)
        for iid in (skirt_proj, top_cut):
            lower = gt.lower_layers(sets_a.own, iid)
            tsig, _reason, _src = gt.key_for(name, iid, base_sha=sha_a, lower=lower)
            cs_i, _, _ = gtc.sig_of(name, iid, gt.params_of(inventory.get_item(iid)), base_sha=sha_a, lower=lower,
                                    wait=False)
            dpath = gt.drape_path(name, iid, tsig)
            dpath.parent.mkdir(parents=True, exist_ok=True)
            dpath.write_bytes(b"drape-" + iid.encode())
            dpath.with_suffix(".json").write_text(json.dumps({"accepted": True, "cut_sig": cs_i}), encoding="utf-8")
        figure.invalidate()
        wanted_a, delivered_a = figure._delivered(name, profile=get_character_profile(name))
        for view in base_body.dressed_views():
            kind = base_body._kind(view)
            (refs / f"{kind}_{wanted_a.signature}.png").write_bytes((refs / f"{kind}_{bsig_a}.png").read_bytes())
            (refs / f"{kind}_{wanted_a.signature}.json").write_text(json.dumps({
                "base_signature": bsig_a, "copy_of": bsig_a,
                "source_image_sha256": base_body.file_sha256(refs / f"{kind}_{bsig_a}.png"),
                "figure": delivered_a.as_dict(),
            }), encoding="utf-8")
        (mdir / f"{wanted_a.signature}.glb").write_bytes(b"outfit-a")
        (mdir / f"{wanted_a.signature}.json").write_text(json.dumps({
            "rig": "mixamo", "format": "glb", "signature": wanted_a.signature,
            "base_signature": bsig_a, "base_model_sha256": sha_a,
            "figure": delivered_a.as_dict(),
        }), encoding="utf-8")
        figure.invalidate()
        plan_a = figure_build.plan(name, explicit=False)
        check("[6] head A plan has no plain_body/cut_texture and 0 hub jobs",
              ([s.name for s in plan_a if s.name in ("plain_body", "cut_texture")],
               figure_build.cost(name, plan_a)["hub_jobs"]),
              ([], 0))

        # (a) Trial = wear H_body2 (no plain body for H_body2): 6 (plain_body) + 2 (cut_texture of top_cut) = 8.
        prof_a = get_character_profile(name)
        trial_b = {**prof_a, "equipped_mesh_pieces": {"hair": H_body2}}
        check("[6a] cut_key on trial_b -> NO_BASE",
              (gtc.cut_key(name, top_cut, profile=trial_b)["sig"],
               gtc.cut_key(name, top_cut, profile=trial_b)["reason"]),
              (None, gt.NO_BASE))
        steps_b = figure_build.plan(name, profile=trial_b, explicit=False)
        cut_steps_b = [(s.item_id, s.jobs, s.label) for s in steps_b if s.name == "cut_texture"]
        check("[6a] trial_b plan has cut_texture(top_cut, 2, estimate) and none for skirt_proj",
              cut_steps_b,
              [(top_cut, 2, gct.BUILD_LABEL_ESTIMATE.format(name="Silk Top", n=2))])
        est_b = garment_hair.wear_estimate(name, H_body2)
        check("[6a] wear_estimate(H_body2): hub_jobs=8, due_now=0, extra=8",
              (est_b["automatic"], est_b["hub_jobs"], est_b["due_now"], est_b["extra"]),
              (True, 8, 0, 8))

        # (b) Wear H_body2 now (no plain body yet -> due_now=8); trial = wear H_body again -> no plain_body, no cut_texture, extra=0.
        check("[6b] wear H_body2", garment_hair.wear_hairstyle(name, H_body2, request=False), True)
        prof_b = get_character_profile(name)
        trial_a = {**prof_b, "equipped_mesh_pieces": {"hair": H_body}}
        steps_back = figure_build.plan(name, profile=trial_a, explicit=False)
        check("[6b] trial_a plan has no plain_body and no cut_texture",
              [s.name for s in steps_back if s.name in ("plain_body", "cut_texture")], [])
        est_back = garment_hair.wear_estimate(name, H_body)
        check("[6b] wear_estimate(H_body) while H_body2 worn: hub_jobs=0, due_now=8, extra=0",
              (est_back["automatic"], est_back["hub_jobs"], est_back["due_now"], est_back["extra"]),
              (True, 0, 8, 0))

        # (c) hairstyle_delete.delete_estimate while H_body is worn and no bald plain body is stored -> 6 + 2 = 8.
        check("[6c] wear H_body again", garment_hair.wear_hairstyle(name, H_body, request=False), True)
        bald_files = [*refs.glob(f"*_{bsig_bald}.*"), *mdir.glob(f"{bsig_bald}.*")]
        saved_bald = [(p, p.read_bytes()) for p in bald_files]
        try:
            for p, _raw in saved_bald:
                p.unlink()
            with base_body._status_lock:
                base_body._stored_base_memo.clear()
            figure.invalidate()
            del_est = hairstyle_delete.delete_estimate(name, H_body)
            check("[6c] delete_estimate(H_body) without bald base: automatic=True, hub_jobs=8",
                  (del_est["automatic"], del_est["hub_jobs"]), (True, 8))
            check("[6c] delete_estimate steps include plain_body and cut_texture estimate",
                  any("Plain body:" in s for s in del_est["steps"])
                  and gct.BUILD_LABEL_ESTIMATE.format(name="Silk Top", n=2) in del_est["steps"],
                  True)
        finally:
            for p, raw in saved_bald:
                p.write_bytes(raw)
            with base_body._status_lock:
                base_body._stored_base_memo.clear()
            figure.invalidate()

        # (d) Old-code proof pinned to 7f17a52ee by text.
        old_fb_src = subprocess.run(["git", "-C", str(ROOT), "show", f"{OLD_COMMIT}:app/core/figure_build.py"],
                                    capture_output=True, text=True, check=True).stdout
        check(f"[6d] {OLD_COMMIT}:figure_build.py called _cut_texture_step(character_name, item_id) with no profile",
              "def _cut_texture_step(character_name: str, item_id: str)" in old_fb_src
              and "_cut_texture_step(character_name, item_id)" in old_fb_src,
              True)

    if FAILS:
        print(f"\nFAIL: {', '.join(FAILS)}")
        return 1
    print("\nPASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
