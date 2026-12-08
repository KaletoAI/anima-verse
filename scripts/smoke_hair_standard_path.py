#!/usr/bin/env python3
"""Standard plain-body hair path: the head is part of ``base_identity`` and
existing base sets are stamped once at boot (app/core/garment_hair.py,
app/core/base_body.py, app/core/figure_migration.py).

Usage:
    ./.venv/bin/python scripts/smoke_hair_standard_path.py

Throwaway storage + instance with a copy of the repo's ``human`` package.
No server, no hub, no LLM, no GPU: network connects are refused and renders /
builds / assemblies are stubbed.

Fixture: humanoid ``Demo`` (template ``human-default``, female, 30, 168 cm,
olive skin, green eyes, athletic build, profile image ``Demo_1.png`` of 108
bytes) owning three hairstyles:
  H1: mode ``body``,     description ``"short black hair"``
  H2: mode ``body``,     description ``"long red hair"``
  H3: mode ``hairdeck``, description ``"braided blonde hair"``

Expected values, derived by hand from decision 2026-11-27 and owner decision
2026-12-07 (buzz cut for put-on hair, ``BASE_BODY_VERSION = 3``):
  Base appearance of Demo (human slots flagged ``base_body: true``):
    APPEARANCE = "female, 30 years old, green eyes, olive skin, average height, athletic build"
  Profile image id: ["Demo_1.png", 108], BASE_BODY_VERSION = 3
  (``_FROZEN_CARRY_VERSION = 2`` for ``c45ca39ee``).

  [1] ``garment_hair.body_hair_text("Demo")``:
      H1 worn -> "short black hair" (mode ``body``);
      H2 worn -> "long red hair" (mode ``body``);
      H3 worn -> "" (mode ``hairdeck`` -> not hair in the body);
      nothing worn (``equipped_mesh_pieces`` empty) -> "".
      ``in_plain_body("Demo", item)``: True only for the worn ``body``
      hairstyle (H1 when H1 worn -> True, H2/H3 -> False; H3 when H3 worn ->
      False).

  [2] ``base_body.base_identity("Demo")`` hashes
      ``{"appearance": APPEARANCE, "head": <base_head>,
      "profile_image": ["Demo_1.png", 108], "version": 3}``:
      H1 worn != H2 worn (different ``head``);
      nothing worn while H3 (a put-on hairstyle) is owned keeps the buzz cut
      (``_buzz_item``: taking the hair off costs no new base), so H3 worn ==
      nothing worn (``head == "buzz"`` — the blonde colour only in the prompt,
      owner 2026-12-08) != the bald ``head == ""`` value ID_BALD =
      ``base_identity("Demo", head="")``, and ``base_identity("Demo",
      head="buzz")`` == the H3-worn value (even while H1 is worn).

  [3] Plain-body prompt texts:
      With H3 worn (``hairdeck``, ``"braided blonde hair"``):
      ``base_character("Demo", "front")``, the joined front prompt and
      ``base_prompt("Demo", "back")[0]`` contain ``buzz_head`` with ``"blonde"``
      and no ``"completely bald"``; ``base_prompt("Demo", "front")[1]`` starts
      with ``BUZZ_HAIR_NEGATIVE``.
      With nothing worn (H3 still owned): the same blonde buzz texts as H3 worn.
      With H1 worn (``hair_text == "short black hair"``):
      ``base_character("Demo", "front")``, the joined front prompt and
      ``base_prompt("Demo", "back")[0]`` contain ``"short black hair"`` and do
      not contain ``"completely bald"``; ``base_prompt("Demo", "front")`` has
      the hair-off-chest pose clause and ``HAIRED_BASE_NEGATIVE`` (no
      ``"completely bald"``).

  [4] Boot migration ``figure_migration.stamp_base_heads_once``:
      OLD_ID = "base" + md5(json.dumps({"version": 2, "appearance": APPEARANCE,
      "profile_image": ["Demo_1.png", 108]}, sort_keys=True))[:8].
      A stored base set written by hand under ``OLD_ID`` (front + back PNG and
      JSON, front ``final_prompt`` containing ``"short black hair"``,
      ``base_identity`` = ``OLD_ID``), profile ``base_hairstyle`` = H1, H1 worn.
      While ``HAIRSTYLE_FLAG`` ("migrated_hairstyle_items") is unset,
      ``stamp_base_heads_once()`` waits: returns ``None``, leaves
      ``HEAD_STAMP_FLAG`` unset, leaves ``base_hairstyle`` in the profile, and
      leaves the sidecar unchanged (``base_identity`` == ``OLD_ID``, no
      ``head`` key).
      Once ``HAIRSTYLE_FLAG`` = "1", ``stamp_base_heads_once()`` runs:
        - front and back sidecar ``base_identity`` ==
          ``base_identity("Demo", head="short black hair")``;
        - neither sidecar carries a ``head`` key;
        - ``base_signature("Demo")`` == ``OLD_ID`` (the file name is kept);
        - the profile no longer has a ``base_hairstyle`` key;
        - world_kv ``HEAD_STAMP_FLAG`` ("stamped_base_heads") == "1";
        - a second call returns ``None`` and leaves the sidecar mtime unchanged.

  [5] Contradicting bald front stamps bald:
      Same setup on ``model_refs`` (flag cleared), except the front sidecar's
      ``final_prompt`` contains ``"completely bald"`` while ``base_hairstyle``
      = H1 ("short black hair"): the stored images are bald, so
      ``stamp_base_heads_once()`` stamps every ``tpose*_<OLD_ID>.json`` with
      ``base_identity == base_identity("Demo", head="")`` (no ``head`` key),
      ``base_signature("Demo")`` for H1 worn is ``id_h1 != OLD_ID`` while
      ``stored_base_of_head("Demo", "") == OLD_ID``, and ``base_hairstyle`` is
      dropped from the profile.

  [5b] Frozen ``c45ca39ee`` rule without ``base_hairstyle``:
      A character WITHOUT ``base_hairstyle`` in its profile, wearing H1 (mode
      ``body``, ``"short black hair"``):
        - with a bald stored front (``"completely bald"`` in ``final_prompt``),
          ``_old_base_head`` is ``""`` (bald), matching the prompt → stamped
          with ``base_identity("Demo", head="")`` (and no ``head`` key);
        - with a haired stored front (``"short black hair"`` in
          ``final_prompt``), ``_old_base_head`` is ``""`` while ``bald`` is
          False → mismatch, NOT stamped (``base_identity`` stays ``OLD_ID``);
        - once ``HEAD_STAMP_FLAG`` = "1", ``figure_migration._migrate_hairstyle``
          on a newly added legacy character ``Late`` (``hair_method`` = ``"body"``,
          short black hair) mints and wears its hairstyle, drops ``hair_method``,
          and writes NO ``base_hairstyle`` key into its profile.

  [6] Old-code proofs pinned to ``c45ca39ee`` and ``7f17a52ee``:
      - ``git show c45ca39ee:app/core/base_body.py`` executed as its own module
        gives the SAME ``base_identity`` for H1 worn and H2 worn (both equal to
        ``OLD_ID``, because ``head`` was not part of the identity payload).
      - ``git show 7f17a52ee:app/core/figure_migration.py`` has ``_old_base_head``
        falling back to ``garment_hair.body_hair_text`` without the legacy key.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

#: Commit before the hairstd series — never HEAD.
BEFORE = "c45ca39ee"
#: Commit before brief 10 fixed ``_old_base_head`` — never HEAD.
BEFORE_OLD_HEAD_FIX = "7f17a52ee"

FAILS = []
PNG = b"\x89PNG\r\n\x1a\n" + b"1" * 100  # 108 bytes
APPEARANCE = "female, 30 years old, green eyes, olive skin, average height, athletic build"


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}" + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


def block_network():
    import socket

    def refuse(*_a, **_kw):
        raise OSError("network blocked in smoke")

    socket.socket.connect = refuse


def old_base_body_module() -> types.ModuleType:
    src = subprocess.run(["git", "show", f"{BEFORE}:app/core/base_body.py"],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    mod = types.ModuleType(f"base_body_{BEFORE}")
    mod.__file__ = f"base_body_{BEFORE}.py"
    exec(compile(src, mod.__file__, "exec"), mod.__dict__)
    return mod


def set_profile_hair(name: str, worn_id: str, base_id=None) -> None:
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_profile, save_character_profile
    with keyed_lock("character_profile", name):
        prof = get_character_profile(name) or {}
        if worn_id:
            prof["equipped_mesh_pieces"] = {"hair": worn_id}
        else:
            prof["equipped_mesh_pieces"] = {}
        if base_id is not None:
            if base_id:
                prof["base_hairstyle"] = base_id
            else:
                prof.pop("base_hairstyle", None)
        if not save_character_profile(name, prof):
            raise RuntimeError("save_character_profile failed")


def write_old_set(refs: Path, sig: str, final_prompt: str) -> None:
    for p in refs.glob("tpose*"):
        p.unlink()
    for kind, created in (("tpose", "2026-11-20T10:00:00+00:00"),
                          ("tpose_back", "2026-11-20T10:05:00+00:00")):
        (refs / f"{kind}_{sig}.png").write_bytes(PNG)
        meta = {"base_signature": sig, "base_identity": sig, "created_at": created,
                "prompt": "standing upright facing the camera, A-pose",
                "final_prompt": final_prompt if kind == "tpose" else "",
                "prompt_rules": "a74a",
                "reference_images": {"input_reference_image_1": "Demo_1.png"}}
        (refs / f"{kind}_{sig}.json").write_text(json.dumps(meta), encoding="utf-8")


def main() -> int:
    block_network()
    with tempfile.TemporaryDirectory(prefix="hair-std-path-") as tmp:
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
        config.load(paths.get_config_path(), instance_path=root / "instance/config.json")
        from app.core import db
        db.init_schema()
        plugins = root / "plugins"
        shutil.copytree(ROOT / "plugins" / "human", plugins / "human")
        from app.plugins.loader import discover_packages
        discover_packages(plugins, force=True)

        from app.core import base_body, expression_regen, figure_build, figure_migration, garment_assembly, garment_hair
        from app.core.model_refs import get_model_refs_dir
        from app.models import inventory
        from app.models.character import get_character_images_dir, get_character_profile, save_character_profile
        from app.models.world import get_world_setting, set_world_setting

        # Stub every build, assembly and image render.
        figure_build.request = lambda *_a, **_kw: None
        garment_assembly.schedule = lambda *_a, **_kw: None
        expression_regen.render_character_image = lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("no render may run in this smoke"))

        name = "Demo"
        profile = {"template": "human-default", "gender": "female", "age": 30, "height": 168,
                   "body_slots": {"skin": {"tone": "olive"}, "eyes": {"color": "green"},
                                  "build": {"type": "athletic"},
                                  "hair": {"length": "short", "color": "black"}}}
        check("create Demo", save_character_profile(name, profile, create_new=True), True)
        images = get_character_images_dir(name)
        images.mkdir(parents=True, exist_ok=True)
        (images / "Demo_1.png").write_bytes(PNG)
        set_profile_hair(name, "")
        from app.core.keyed_lock import keyed_lock
        with keyed_lock("character_profile", name):
            stored = get_character_profile(name)
            stored["profile_image"] = "Demo_1.png"
            check("save profile image", save_character_profile(name, stored), True)

        h1 = garment_hair.create_hairstyle(name, "short black hair", "body")
        h2 = garment_hair.create_hairstyle(name, "long red hair", "body")
        h3 = garment_hair.create_hairstyle(name, "braided blonde hair", "hairdeck")
        item_h1 = inventory.get_item(h1)
        item_h2 = inventory.get_item(h2)
        item_h3 = inventory.get_item(h3)

        check("appearance matches hand derivation", base_body.base_appearance(name), APPEARANCE)

        print("[1] body_hair_text and in_plain_body")
        set_profile_hair(name, h1)
        check("H1 worn -> short black hair", garment_hair.body_hair_text(name), "short black hair")
        check("in_plain_body (H1 worn)", (garment_hair.in_plain_body(name, item_h1),
                                          garment_hair.in_plain_body(name, item_h2),
                                          garment_hair.in_plain_body(name, item_h3)), (True, False, False))
        set_profile_hair(name, h2)
        check("H2 worn -> long red hair", garment_hair.body_hair_text(name), "long red hair")
        check("in_plain_body (H2 worn)", (garment_hair.in_plain_body(name, item_h1),
                                          garment_hair.in_plain_body(name, item_h2)), (False, True))
        set_profile_hair(name, h3)
        check("H3 worn -> ''", garment_hair.body_hair_text(name), "")
        check("in_plain_body (H3 worn)", garment_hair.in_plain_body(name, item_h3), False)
        set_profile_hair(name, "")
        check("nothing worn -> ''", garment_hair.body_hair_text(name), "")

        print("[2] base_identity includes the head")
        set_profile_hair(name, h1)
        id_h1 = base_body.base_identity(name)
        want_id_h1 = "base" + hashlib.md5(json.dumps(
            {"version": 3, "appearance": APPEARANCE, "profile_image": ["Demo_1.png", 108],
             "head": "short black hair"}, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:8]
        check("id_h1 matches hand formula", id_h1, want_id_h1)
        check("explicit head='' while H1 worn", base_body.base_identity(name, head=""),
              "base" + hashlib.md5(json.dumps(
                  {"version": 3, "appearance": APPEARANCE, "profile_image": ["Demo_1.png", 108],
                   "head": ""}, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:8])
        set_profile_hair(name, h2)
        id_h2 = base_body.base_identity(name)
        set_profile_hair(name, h3)
        id_h3 = base_body.base_identity(name)
        set_profile_hair(name, "")
        id_none = base_body.base_identity(name)
        check("H1 != H2", id_h1 != id_h2, True)
        check("H1 != H3", id_h1 != id_h3, True)
        id_bald = base_body.base_identity(name, head="")
        check("nothing worn with H3 owned keeps the buzz identity", id_none, id_h3)
        check("bald identity differs from the buzz one", id_bald != id_h3, True)
        set_profile_hair(name, h1)
        check("base_identity(head='buzz') == H3 value",
              base_body.base_identity(name, head="buzz"), id_h3)

        print("[3] base prompts follow the worn head")
        buzz_blonde = ("a very short buzz cut, close-cropped blonde hair about 3 mm long covering the whole scalp, "
                       "natural hairline, the head shape exactly as in the image")
        set_profile_hair(name, h3)
        block_h3 = base_body.base_character(name, "front")
        pose_h3, neg_h3 = base_body.base_prompt(name, "front")
        style_h3 = config.get_use_case_prompts("base_front", "natural", clothed=False,
                                               character=block_h3)["prompt_style"]
        full_front_h3 = config.join_style_prompt(style_h3, pose_h3, block_h3)
        back_h3, _ = base_body.base_prompt(name, "back")
        check("H3 front block has blonde buzz cut, not bald",
              (buzz_blonde in block_h3, "completely bald" in block_h3), (True, False))
        check("H3 full front prompt has blonde buzz cut, not bald",
              (buzz_blonde in full_front_h3, "completely bald" in full_front_h3), (True, False))
        check("H3 back prompt has blonde buzz cut, not bald",
              (buzz_blonde in back_h3, "completely bald" in back_h3), (True, False))
        check("H3 front negative is buzz negative", neg_h3.startswith(base_body.BUZZ_HAIR_NEGATIVE), True)

        set_profile_hair(name, "")
        block_none = base_body.base_character(name, "front")
        pose_none, neg_none = base_body.base_prompt(name, "front")
        style_none = config.get_use_case_prompts("base_front", "natural", clothed=False,
                                                 character=block_none)["prompt_style"]
        full_front_none = config.join_style_prompt(style_none, pose_none, block_none)
        back_none, _ = base_body.base_prompt(name, "back")
        check("nothing worn (H3 owned): front block has the blonde buzz cut", (buzz_blonde in block_none,
              "completely bald" in block_none), (True, False))
        check("nothing worn (H3 owned): full front prompt has the buzz cut", buzz_blonde in full_front_none, True)
        check("nothing worn (H3 owned): back prompt has the buzz cut", buzz_blonde in back_none, True)
        check("nothing worn (H3 owned): buzz negative", neg_none.startswith(base_body.BUZZ_HAIR_NEGATIVE), True)

        set_profile_hair(name, h1)
        block_h1 = base_body.base_character(name, "front")
        pose_h1, neg_h1 = base_body.base_prompt(name, "front")
        style_h1 = config.get_use_case_prompts("base_front", "natural", clothed=False,
                                               character=block_h1)["prompt_style"]
        full_front_h1 = config.join_style_prompt(style_h1, pose_h1, block_h1)
        back_h1, _ = base_body.base_prompt(name, "back")
        check("H1 front block has hair, not bald",
              ("short black hair" in block_h1, "completely bald" in block_h1), (True, False))
        check("H1 full front prompt has hair, not bald",
              ("short black hair" in full_front_h1, "completely bald" in full_front_h1), (True, False))
        check("H1 back prompt has hair, not bald",
              ("short black hair" in back_h1, "completely bald" in back_h1), (True, False))
        check("H1 front pose/neg haired, not bald",
              ("completely bald" in pose_h1, neg_h1.startswith(base_body.HAIRED_BASE_NEGATIVE)), (False, True))

        print("[4] stamp_base_heads_once stamps matching stored base set")
        old_id = "base" + hashlib.md5(json.dumps(
            {"version": 2, "appearance": APPEARANCE, "profile_image": ["Demo_1.png", 108]},
            sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:8]
        check("old_id != id_h1", old_id != id_h1, True)
        refs = get_model_refs_dir(name)
        refs.mkdir(parents=True, exist_ok=True)
        set_profile_hair(name, h1, base_id=h1)
        write_old_set(refs, old_id, f"a full-body render, short black hair, {APPEARANCE}")
        front_json = refs / f"tpose_{old_id}.json"
        back_json = refs / f"tpose_back_{old_id}.json"
        with base_body._status_lock:
            base_body._stored_base_memo.clear()
        check("waits while HAIRSTYLE_FLAG unset", figure_migration.stamp_base_heads_once(), None)
        check("HEAD_STAMP_FLAG stays unset", bool(get_world_setting(figure_migration.HEAD_STAMP_FLAG)), False)
        check("base_hairstyle kept while waiting", (get_character_profile(name) or {}).get("base_hairstyle"), h1)
        unmigrated_meta = json.loads(front_json.read_text(encoding="utf-8"))
        check("sidecar unchanged while waiting",
              (unmigrated_meta.get("base_identity"), "head" in unmigrated_meta), (old_id, False))

        set_world_setting(figure_migration.HAIRSTYLE_FLAG, "1")
        stamped = figure_migration.stamp_base_heads_once()
        check("migration result", stamped, {"Demo": old_id})
        check("world flag set", get_world_setting(figure_migration.HEAD_STAMP_FLAG), "1")
        check("profile has no base_hairstyle key", "base_hairstyle" in (get_character_profile(name) or {}), False)
        front_meta = json.loads(front_json.read_text(encoding="utf-8"))
        back_meta = json.loads(back_json.read_text(encoding="utf-8"))
        check("front stamped identity, no head key",
              (front_meta.get("base_identity"), "head" in front_meta), (id_h1, False))
        check("back stamped identity, no head key",
              (back_meta.get("base_identity"), "head" in back_meta), (id_h1, False))
        check("base_signature == old_id (file name kept)", base_body.base_signature(name), old_id)

        mtime_before = front_json.stat().st_mtime_ns
        time.sleep(0.01)
        check("second run returns None", figure_migration.stamp_base_heads_once(), None)
        check("sidecar mtime unchanged", front_json.stat().st_mtime_ns, mtime_before)

        print("[5] contradicting bald front prompt stamps bald ('')")
        set_world_setting(figure_migration.HEAD_STAMP_FLAG, "")
        set_profile_hair(name, h1, base_id=h1)
        write_old_set(refs, old_id, f"a full-body render, completely bald with a smooth bare scalp, {APPEARANCE}")
        with base_body._status_lock:
            base_body._stored_base_memo.clear()
        stamped_mismatch = figure_migration.stamp_base_heads_once()
        check("bald front contradiction stamped", stamped_mismatch, {"Demo": old_id})
        check("base_hairstyle dropped on contradiction too", "base_hairstyle" in (get_character_profile(name) or {}), False)
        for view_json in sorted(refs.glob(f"tpose*_{old_id}.json")):
            meta_v = json.loads(view_json.read_text(encoding="utf-8"))
            check(f"{view_json.name} stamped bald identity, no head key",
                  (meta_v.get("base_identity"), "head" in meta_v), (id_bald, False))
        check("stored_base_of_head('') == old_id", base_body.stored_base_of_head(name, ""), old_id)
        check("base_signature != old_id while H1 worn", base_body.base_signature(name) != old_id, True)
        check("base_signature == new identity", base_body.base_signature(name), id_h1)

        print("[5b] without base_hairstyle, old plain body was bald ('')")
        set_world_setting(figure_migration.HEAD_STAMP_FLAG, "")
        set_profile_hair(name, h1, base_id="")
        check("no base_hairstyle key while H1 worn", "base_hairstyle" in (get_character_profile(name) or {}), False)
        write_old_set(refs, old_id, f"a full-body render, completely bald with a smooth bare scalp, {APPEARANCE}")
        with base_body._status_lock:
            base_body._stored_base_memo.clear()
        stamped_no_key_bald = figure_migration.stamp_base_heads_once()
        check("no key + bald front -> stamped", stamped_no_key_bald, {"Demo": old_id})
        bald_stamped_meta = json.loads(front_json.read_text(encoding="utf-8"))
        check("stamped with bald identity, no head key",
              (bald_stamped_meta.get("base_identity"), "head" in bald_stamped_meta), (id_bald, False))

        set_world_setting(figure_migration.HEAD_STAMP_FLAG, "")
        set_profile_hair(name, h1, base_id="")
        write_old_set(refs, old_id, f"a full-body render, short black hair, {APPEARANCE}")
        with base_body._status_lock:
            base_body._stored_base_memo.clear()
        stamped_no_key_haired = figure_migration.stamp_base_heads_once()
        check("no key + haired front -> mismatch, not stamped", stamped_no_key_haired, {})
        haired_unstamped_meta = json.loads(front_json.read_text(encoding="utf-8"))
        check("sidecar untouched on no-key haired mismatch",
              (haired_unstamped_meta.get("base_identity"), "head" in haired_unstamped_meta), (old_id, False))
        check("HEAD_STAMP_FLAG is set", get_world_setting(figure_migration.HEAD_STAMP_FLAG), "1")
        check("create Late with legacy hair_method", save_character_profile(
            "Late", {**profile, "hair_method": "body"}, create_new=True), True)
        late_id, late_dropped = figure_migration._migrate_hairstyle("Late")
        late_prof = get_character_profile("Late") or {}
        check("with HEAD_STAMP_FLAG set, _migrate_hairstyle writes no base_hairstyle",
              (bool(late_id), (late_prof.get("equipped_mesh_pieces") or {}).get("hair"),
               "base_hairstyle" in late_prof, late_dropped),
              (True, late_id, False, ["hair_method"]))

        print(f"[6] old code ({BEFORE}, {BEFORE_OLD_HEAD_FIX}) proofs")
        old_bb = old_base_body_module()
        set_profile_hair(name, h1, base_id=h1)
        old_h1 = old_bb.base_identity(name)
        set_profile_hair(name, h2, base_id=h1)
        old_h2 = old_bb.base_identity(name)
        check("old base_identity equal for H1 and H2 worn", (old_h1 == old_h2, old_h1 == old_id), (True, True))
        old_mig_src = subprocess.run(["git", "show", f"{BEFORE_OLD_HEAD_FIX}:app/core/figure_migration.py"],
                                     cwd=ROOT, capture_output=True, text=True, check=True).stdout
        old_fn_block = old_mig_src.split("def _old_base_head(", 1)[1].split("\ndef ", 1)[0]
        check(f"{BEFORE_OLD_HEAD_FIX} _old_base_head returned body_hair_text without key",
              "return garment_hair.body_hair_text(name, profile)" in old_fn_block, True)

    if FAILS:
        print(f"FAILED: {', '.join(FAILS)}")
        return 1
    print("ALL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
