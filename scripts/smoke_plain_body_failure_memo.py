#!/usr/bin/env python3
"""Plain-body failure memo (brief 11, finding 3:
``base_body.record_plain_body_failure`` / ``plain_body_failure`` /
``clear_plain_body_failure``, ``figure_build.plan`` / ``_run_planned`` /
``figure_info`` / ``dismiss_failure``).

Usage:
    ./.venv/bin/python scripts/smoke_plain_body_failure_memo.py

Throwaway storage + instance (``paths.init`` before any world-DB import), a
copy of the ``human`` package, network blocked, every producer stubbed — no
server, no hub, no LLM, no GPU.

Fixture: pipeline humanoid ``Demo`` (``human-roleplay``, female, 30, 168 cm, no
profile picture -> ``front_reference == {"method": "text"}``) with Build
automatically ON, wearing own ``body`` hairstyle ``h_a`` (``"short black hair"``)
and an in-body coat ``coat_in`` (so ``wanted.shape != bsig`` would plan ``shape``
if a missing plain body were not held), plus unworn ``body`` hairstyle ``h_b``
(``"long red hair"``). No plain body is stored yet (``reason == "missing"``).
Stubs: ``base_skin.enabled -> False``, ``model3d.mesh_hub_stages -> ["mesh",
"rig"]`` (2 stages), ``base_body.dressed_view_jobs -> 3``.

Hand derivation of expected values:
  Missing plain body rebuild steps: 4 views x 1 + mesh 1 + rig 1 = 6 hub jobs,
  label ``"Plain body: views 4 + mesh + rig"``.
  In-body shape rebuild jobs when ``rebased``: views 3 + mesh 1 + rig 1 = 5 hub
  jobs -> manual Build total = 6 + 5 = 11 hub jobs.

  [1] Missing base + recorded failure memo for ``id_a = base_identity("Demo")``:
      - ``plain_body_failure("Demo")`` returns ``{"error": ERR, "failed_at": ...}``;
      - automatic ``planned_work("Demo", explicit=False)``:
        ``planned`` is ``[Step("plain_body", "... — failed — Retry", 6,
        failed=ERR)]`` ONLY (no ``shape``, ``views``, ``fits`` or ``assemble``
        planned on a base that does not exist and will not come), and
        ``work == []`` (no ``plain_body``, 0 runnable steps);
      - manual ``planned_work("Demo", explicit=True)``: ``planned[0]`` is
        ``plain_body`` with ``failed == ERR`` and ``jobs == 6``, followed by
        ``shape`` (5) + ``views`` (0) + ``assemble`` (0), ``work`` keeps all 4
        steps (total 11 hub jobs);
      - ``figure_info("Demo")``: ``status == "failed"``, ``problem`` has
        ``step == "plain_body"``, ``detail == ERR``, ``held == True``,
        ``jobs == 11``;
      - ``wear_estimate("Demo", "h_b")``: ``due_now == 0`` (the held plain body
        of ``h_a`` is not runnable automatically), ``hub_jobs == 6 + 5 == 11``,
        ``extra == 11``; while ``h_b`` is worn (no memo for ``h_b`` ->
        ``due_now == 11``), ``wear_estimate("Demo", "h_a")`` has ``hub_jobs ==
        0`` (held!), ``extra == 0``; ``hairstyle_delete.delete_estimate`` when
        the fallback head is held also counts 0 hub jobs.

  [2] Input change invalidates the memo:
      - Identity change: wearing ``h_b`` changes ``base_identity`` (``id_b !=
        id_a``) -> ``plain_body_failure("Demo")`` is ``None``, automatic
        ``planned_work("Demo", explicit=False)[1]`` starts with ``plain_body``
        (6 jobs);
      - Non-identity input change on ``h_a``: ``base_skin.enabled -> True``
        changes ``prompt_fingerprint`` while ``base_identity`` stays ``id_a`` ->
        ``plain_body_failure("Demo")`` is ``None`` and automatic ``work`` has
        ``plain_body`` again.

  [3] ``_run_planned`` recording rules (``_run_plain_body`` stubbed):
      - stubbed to return ``"views front — hand gate refused"`` -> memo written
        for ``id_a`` with that error; a second automatic ``_run_planned`` sees
        nothing runnable and does NOT call ``_run_plain_body`` (0 calls);
      - manual ``_run_planned(..., automatic=False)`` DOES call
        ``_run_plain_body``; stubbed to return ``""`` -> memo cleared
        (``plain_body_failure("Demo") is None``);
      - stubbed to raise ``BackendBusyError("queue full")`` -> no memo written;
      - stubbed to raise ``MediaGenerationDisabled("media off")`` -> no memo;
      - stubbed to return ``view_facing.HOLD_PREFIX + "left unsure"`` -> no
        memo;
      - ``dismiss_failure("Demo", "plain_body")`` clears a written memo and
        returns ``True``.

  [4] Real ``_run_plain_body`` via ``_run_planned`` on missing views
      (``generate_base_images`` stubbed, no ``raise_load``):
      - stub records ``base_body._record("Demo", "front", "busy", busy=True)``
        and returns ``{"front": None}`` -> ``base_status("Demo")["front"]["busy"]``
        is ``True``, ``_run_plain_body`` returns ``StepError(..., transient=True)``,
        and NO memo is written after ``_run_planned``;
      - stub records ``base_body._record("Demo", "front", "hand gate crashed",
        busy=False)`` and returns ``{"front": None}`` -> ``busy`` is ``False``,
        and ``plain_body_failure("Demo")["error"]`` is
        ``"views front, back, left, right — hand gate crashed"``;
      - real ``generate_base_images`` with ``render_character_image`` raising
        ``BackendBusyError("gpu busy")`` -> 1 front render attempt (no second
        hand-gate attempt tried), ``base_status("Demo")[v]["busy"]`` is ``True``
        across all 4 views, and NO memo is written.

  [5] Old-code proof pinned to ``7f17a52ee`` by text:
      ``git show 7f17a52ee:app/core/base_body.py`` has no
      ``record_plain_body_failure``.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OLD_COMMIT = "7f17a52ee"
FAILS = []


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}" + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


def block_network():
    def refuse(*_a, **_kw):
        raise OSError("network blocked in smoke")

    socket.socket.connect = refuse


def main() -> int:
    block_network()
    with tempfile.TemporaryDirectory(prefix="plain-fail-memo-") as tmp:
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

        from app.core import (base_body, base_skin, figure, figure_build, garment_hair, hairstyle_delete, model3d,
                              view_facing)
        from app.core.keyed_lock import keyed_lock
        from app.imagegen.base import BackendBusyError, MediaGenerationDisabled
        from app.models import inventory
        from app.models.character import get_character_profile, save_character_profile

        skin_on = [False]
        base_skin.enabled = lambda: skin_on[0]
        base_skin.applies = lambda *_a, **_k: skin_on[0]
        model3d.mesh_hub_stages = lambda c, sig: ["mesh", "rig"]
        base_body.dressed_view_jobs = lambda: 3

        name = "Demo"
        check("create Demo", save_character_profile(
            name, {"template": "human-roleplay", "gender": "female", "age": 30, "height": 168}, create_new=True), True)

        H_a, H_b = "h_a", "h_b"
        for iid, text in ((H_a, "short black hair"), (H_b, "long red hair")):
            inventory.add_item(name=text.capitalize(), category="garment", owner=name, item_id=iid,
                               prompt_fragment=text,
                               garment={"kind": "hair", "slot": "hair", "body_slot": "hair",
                                        "mesh_mode": "body", "description": text},
                               transferable=False, portable=False)
        coat = inventory.add_item(
            name="Wool Coat", category="outfit_piece", item_id="coat_in", prompt_fragment="wool coat",
            outfit_piece={"slots": ["outer"], "outfit_types": ["casual"], "mesh_mode": "in_body"})["id"]
        inventory.add_to_inventory(name, coat)

        with keyed_lock("character_profile", name):
            prof = get_character_profile(name)
            prof["equipped_mesh_pieces"] = {"hair": H_a}
            prof["equipped_pieces"] = {"outer": coat}
            check("equip h_a + coat_in", save_character_profile(name, prof), True)

        id_a = base_body.base_identity(name)
        ERR = "views front — hand gate refused"

        print("[1] missing base + memo for current identity")
        check("[1] no memo initially", base_body.plain_body_failure(name), None)
        base_body.record_plain_body_failure(name, id_a, ERR)
        memo = base_body.plain_body_failure(name)
        check("[1] memo holds for id_a", (memo is not None and memo["error"] == ERR, bool(memo and memo["failed_at"])),
              (True, True))

        auto_planned, auto_work = figure_build.planned_work(name, explicit=False)
        check("[1] automatic planned holds only failed plain_body (no shape/assemble on missing base)",
              [(s.name, s.jobs, s.failed, s.label) for s in auto_planned],
              [("plain_body", 6, ERR, "Plain body: views 4 + mesh + rig" + figure_build.FAILED_SUFFIX)])
        check("[1] automatic work is empty", auto_work, [])

        man_planned, man_work = figure_build.planned_work(name, explicit=True)
        check("[1] manual plan lists failed plain_body (6) + shape (5) + views (0) + assemble (0)",
              [(s.name, s.jobs, s.failed) for s in man_planned],
              [("plain_body", 6, ERR), ("shape", 5, ""), ("views", 0, ""), ("assemble", 0, "")])
        check("[1] manual work runs all 4 steps (11 hub jobs)",
              ([s.name for s in man_work], figure_build.cost(name, man_work)["hub_jobs"]),
              (["plain_body", "shape", "views", "assemble"], 11))

        info = figure_build.figure_info(name)
        prob = info.get("problem") or {}
        check("[1] figure_info status failed + problem held=True on plain_body (11 jobs)",
              (info["status"], prob.get("step"), prob.get("detail"), prob.get("held"), prob.get("jobs")),
              ("failed", "plain_body", ERR, True, 11))

        est_to_b = garment_hair.wear_estimate(name, H_b)
        check("[1] wear_estimate(H_b): due_now=0 (h_a held), hub_jobs=11, extra=11",
              (est_to_b["automatic"], est_to_b["due_now"], est_to_b["hub_jobs"], est_to_b["extra"]),
              (True, 0, 11, 11))

        garment_hair.wear_hairstyle(name, H_b, request=False)
        est_back_a = garment_hair.wear_estimate(name, H_a)
        check("[1] wear_estimate(H_a) while H_b worn: held h_a costs 0 -> hub_jobs=0, due_now=11, extra=0",
              (est_back_a["hub_jobs"], est_back_a["due_now"], est_back_a["extra"]),
              (0, 11, 0))
        id_bald = base_body.base_identity(name, head="")
        garment_hair.wear_hairstyle(name, H_a, request=False)
        # Record memo for bald head too to verify delete_estimate skips a held fallback plain body.
        with keyed_lock("character_profile", name):
            p_bald = get_character_profile(name)
            p_bald["equipped_mesh_pieces"] = {}
            save_character_profile(name, p_bald)
        base_body.record_plain_body_failure(name, id_bald, "bald failed")
        garment_hair.wear_hairstyle(name, H_a, request=False)
        del_est = hairstyle_delete.delete_estimate(name, H_a)
        check("[1] delete_estimate(H_a) when bald fallback is held -> 0 hub jobs",
              (del_est["automatic"], del_est["hub_jobs"], del_est["steps"]), (True, 0, []))
        base_body.clear_plain_body_failure(name, id_bald)

        print("[2] identity or input change invalidates the memo")
        garment_hair.wear_hairstyle(name, H_b, request=False)
        check("[2] wearing H_b (another head) -> memo does not hold", base_body.plain_body_failure(name), None)
        _, work_b = figure_build.planned_work(name, explicit=False)
        check("[2] automatic work for H_b includes plain_body", [s.name for s in work_b],
              ["plain_body", "shape", "views", "assemble"])

        garment_hair.wear_hairstyle(name, H_a, request=False)
        check("[2] back on H_a -> memo holds again", base_body.plain_body_failure(name)["error"], ERR)
        skin_on[0] = True
        figure.invalidate()
        check("[2] skin step toggled (prompt_fingerprint changed) -> memo does not hold",
              base_body.plain_body_failure(name), None)
        skin_on[0] = False
        base_body.clear_plain_body_failure(name, id_a)
        check("[2] cleared memo", base_body.plain_body_failure(name), None)

        print("[3] _run_planned writes/clears memo and ignores load / media-off / HOLD_PREFIX")
        with keyed_lock("character_profile", name):
            p_plain = get_character_profile(name)
            p_plain["equipped_pieces"] = {}
            save_character_profile(name, p_plain)
        figure.invalidate()

        calls = []
        outcome = [ERR]

        def stub_plain(c, step, explicit=False):
            calls.append(explicit)
            val = outcome[0]
            if isinstance(val, BaseException):
                raise val
            return val

        real_runner = figure_build._RUNNERS["plain_body"]
        figure_build._RUNNERS["plain_body"] = stub_plain
        try:
            figure_build._run_planned(name, "outfit_change", get_character_profile(name), automatic=True)
            check("[3a] automatic error -> ran once, memo written",
                  (calls, (base_body.plain_body_failure(name) or {}).get("error")), ([False], ERR))

            calls.clear()
            figure_build._run_planned(name, "outfit_change", get_character_profile(name), automatic=True)
            check("[3b] second automatic Build -> skipped (0 calls)", calls, [])

            calls.clear()
            outcome[0] = ""
            figure_build._run_planned(name, "manual", get_character_profile(name), automatic=False)
            check("[3c] manual Build runs and clears memo on ''",
                  (calls, base_body.plain_body_failure(name)), ([True], None))

            for label, transient in (
                ("BackendBusyError", BackendBusyError("gateway queue full")),
                ("MediaGenerationDisabled", MediaGenerationDisabled("media off")),
                ("HOLD_PREFIX", view_facing.HOLD_PREFIX + "left side view unsure"),
            ):
                calls.clear()
                outcome[0] = transient
                figure_build._run_planned(name, "outfit_change", get_character_profile(name), automatic=True)
                check(f"[3d] {label} -> ran once, NO memo written",
                      (len(calls), base_body.plain_body_failure(name)), (1, None))

            outcome[0] = "mesh backend failed"
            figure_build._run_planned(name, "outfit_change", get_character_profile(name), automatic=True)
            check("[3e] memo written before dismiss",
                  (base_body.plain_body_failure(name) or {}).get("error"), "mesh backend failed")
            check("[3e] dismiss_failure clears memo", figure_build.dismiss_failure(name, "plain_body"), True)
            check("[3e] memo gone after dismiss", base_body.plain_body_failure(name), None)
        finally:
            figure_build._RUNNERS["plain_body"] = real_runner

        print("[4] real _run_plain_body on missing views: busy status -> no memo, real failure -> memo")
        real_gen_images = base_body.generate_base_images
        view_outcome = [("busy", True)]
        gen_kw = []

        def stub_gen_images(c, **kw):
            gen_kw.append(kw)
            err_text, is_busy = view_outcome[0]
            base_body._record(c, "front", err_text, busy=is_busy)
            return {"front": None}

        base_body.generate_base_images = stub_gen_images
        try:
            figure_build._run_planned(name, "outfit_change", get_character_profile(name), automatic=True)
            st_busy = base_body.base_status(name)["front"]
            check("[4a] generate_base_images called without raise_load", gen_kw, [{"force": True}])
            check("[4a] busy view status -> no memo written",
                  (st_busy["busy"], base_body.plain_body_failure(name)), (True, None))

            gen_kw.clear()
            view_outcome[0] = ("hand gate crashed", False)
            figure_build._run_planned(name, "outfit_change", get_character_profile(name), automatic=True)
            st_fail = base_body.base_status(name)["front"]
            check("[4b] real view failure -> memo written",
                  (st_fail["busy"], (base_body.plain_body_failure(name) or {}).get("error")),
                  (False, "views front, back, left, right — hand gate crashed"))
        finally:
            base_body.generate_base_images = real_gen_images
            base_body._record(name, "front", None)
            base_body.clear_plain_body_failure(name, id_a)

        from app.core import expression_regen
        real_render = expression_regen.render_character_image
        busy_calls = []

        def busy_render(*_a, **kw):
            busy_calls.append(kw.get("raise_load"))
            raise BackendBusyError("gpu busy")

        expression_regen.render_character_image = busy_render
        try:
            figure_build._run_planned(name, "outfit_change", get_character_profile(name), automatic=True)
            st_all = base_body.base_status(name)
            check("[4c] real generate_base_images on BackendBusyError -> 1 attempt (raise_load=True), all 4 busy, no memo",
                  (busy_calls, [st_all[v]["busy"] for v in base_body.BASE_VIEWS], base_body.plain_body_failure(name)),
                  ([True], [True, True, True, True], None))
        finally:
            expression_regen.render_character_image = real_render
            for v in base_body.BASE_VIEWS:
                base_body._record(name, v, None)

        print(f"[5] old-code proof pinned to {OLD_COMMIT}")
        old_bb_src = subprocess.run(["git", "-C", str(ROOT), "show", f"{OLD_COMMIT}:app/core/base_body.py"],
                                    capture_output=True, text=True, check=True).stdout
        check(f"[5] no record_plain_body_failure in {OLD_COMMIT}:app/core/base_body.py",
              "record_plain_body_failure" in old_bb_src, False)

    if FAILS:
        print(f"\nFAIL: {', '.join(FAILS)}")
        return 1
    print("\nPASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
