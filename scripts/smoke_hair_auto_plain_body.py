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
body for ``head == ""`` (bald): all 4 ``BASE_VIEWS`` PNGs + sidecars with the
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
  With ``h_deck`` worn now: bald plain body is current (0), ``h_deck`` chain is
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

        # Store a current bald plain body (head == "").
        bsig_bald = base_body.base_signature(name)
        check("bald signature == base_identity(head='')", bsig_bald, base_body.base_identity(name, head=""))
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
                "base_signature": bsig_bald, "base_identity": bsig_bald, "head": "",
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

    if FAILS:
        print(f"\nFAIL: {', '.join(FAILS)}")
        return 1
    print("\nPASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
