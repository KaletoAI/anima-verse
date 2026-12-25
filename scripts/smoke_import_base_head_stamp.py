#!/usr/bin/env python3
"""Import head stamp for pre-2026-11-28 character packs (brief 11, finding 5:
``figure_migration.stamp_imported_base_head``,
``character_io.import_character_from_zip``).

Usage:
    ./.venv/bin/python scripts/smoke_import_base_head_stamp.py

Throwaway storage + instance (``paths.init`` before any world-DB import), a
copy of the ``human`` package, network blocked, no server, no hub, no LLM, no
GPU.

Fixture: world with ``HAIRSTYLE_FLAG == "1"`` and ``HEAD_STAMP_FLAG == "1"``;
humanoid ``Demo`` (template ``human-default``, female, 30, 168 cm, olive skin,
green eyes, athletic build, profile image ``Demo_1.png`` of 108 bytes) owning
an own ``body`` hairstyle ``H`` (description ``"short black hair"``) worn in
``equipped_mesh_pieces["hair"]`` and recorded in ``base_hairstyle``.

Hand derivation of expected values:
  Base appearance of Demo (human slots flagged ``base_body: true``):
    APPEARANCE = "female, 30 years old, green eyes, olive skin, average height, athletic build"
  Profile image id: ``["Demo_1.png", 108]``, ``BASE_BODY_VERSION = 4``
  (``figure_migration._FROZEN_CARRY_VERSION = 2``).
  Pre-head identity (``figure_migration._old_identity``, frozen at version 2):
    OLD_ID = "base" + md5(json.dumps({"version": 2, "appearance": APPEARANCE,
             "profile_image": ["Demo_1.png", 108]}, sort_keys=True))[:8].
  Identity with head ``"short black hair"`` (version 4) before the words left it (review 2026-12-25):
    WORDS_ID = "base" + md5(json.dumps({"version": 4, "appearance": APPEARANCE,
             "profile_image": ["Demo_1.png", 108], "head": "short black hair"},
             sort_keys=True))[:8].
  Current identity (a body made from a picture is the picture's content and the head):
    NEW_ID = "base" + md5(json.dumps({"version": 4, "picture": sha256 of the 108 bytes,
             "head": "short black hair"}, sort_keys=True))[:8] != OLD_ID.

  Stored old-identity base set exported via ``export_character_to_zip("Demo")``:
    - ``model_refs/tpose_<OLD_ID>.png`` + ``.json`` (``base_identity == OLD_ID``,
      ``final_prompt`` containing ``"short black hair"``);
    - ``model_refs/tpose_back_<OLD_ID>.png`` + ``.json`` (``base_identity ==
      OLD_ID``);
    - ``model3d/<OLD_ID>.glb`` + ``.json`` stub.

  [1] With ``HEAD_STAMP_FLAG == "1"``: delete ``Demo`` (which also removes owned
      hairstyles), import the exported ZIP -> ``status == "success"``, the owned
      hairstyle item is restored, every ``model_refs/tpose*_<OLD_ID>.json``
      carries ``base_identity == NEW_ID`` (and no ``head`` key),
      ``base_hairstyle`` is gone from the profile, and
      ``base_body.base_signature("Demo") == OLD_ID``.
  [1b] The same pack with ``base_identity == WORDS_ID`` in its sidecars and ``PICTURE_STAMP_FLAG == "1"``: NEW_ID after
      the import, ``base_signature == OLD_ID``; without the flag WORDS_ID stays for the next start.
  [2] With ``HEAD_STAMP_FLAG`` unset (``""``): delete ``Demo``, import the ZIP
      -> sidecars stay untouched (``base_identity == OLD_ID``) and
      ``base_hairstyle`` remains in the profile for ``stamp_base_heads_once`` at
      the next start.
  [3] Stamp failure tolerance: with ``HEAD_STAMP_FLAG == "1"`` and
      ``figure_migration.stamp_imported_base_head`` monkeypatched to raise
      ``RuntimeError("stamp boom")``, ``import_character_from_zip(...,
      overwrite=True)`` logs a warning and still returns ``status == "success"``.
  [4] Old-code proof pinned to ``7f17a52ee`` by text:
      ``git show 7f17a52ee:app/core/character_io.py`` contains no
      ``stamp_imported_base_head``.
"""
import hashlib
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
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf"
    b"\xc0\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
) + b"\x00" * 39  # 108 bytes
APPEARANCE = "female, 30 years old, green eyes, olive skin, average height, athletic build"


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
    with tempfile.TemporaryDirectory(prefix="import-head-stamp-") as tmp:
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

        from app.core import base_body, character_io, figure_migration, garment_hair
        from app.core.model_refs import get_model_refs_dir
        from app.models import inventory
        from app.models.character import (delete_character, get_character_dir, get_character_profile,
                                          save_character_profile)
        from app.models.world import set_world_setting

        set_world_setting(figure_migration.HAIRSTYLE_FLAG, "1")
        set_world_setting(figure_migration.HEAD_STAMP_FLAG, "1")

        name = "Demo"
        profile = {
            "template": "human-default", "gender": "female", "age": 30, "height": 168,
            "profile_image": "Demo_1.png",
            "body_slots": {
                "eyes": {"color": "green"},
                "skin": {"tone": "olive"},
                "build": {"type": "athletic"},
                "hair": {"length": "short", "color": "black"},
            },
        }
        check("create Demo", save_character_profile(name, dict(profile), create_new=True), True)
        img_dir = get_character_dir(name) / "images"
        img_dir.mkdir(parents=True, exist_ok=True)
        (img_dir / "Demo_1.png").write_bytes(PNG)
        check("profile image 108 bytes", (img_dir / "Demo_1.png").stat().st_size, 108)

        h_id = garment_hair.create_hairstyle(name, "short black hair", mode="body")
        prof = get_character_profile(name)
        prof["equipped_mesh_pieces"] = {"hair": h_id}
        prof["base_hairstyle"] = h_id
        check("save profile with H + base_hairstyle", save_character_profile(name, prof), True)

        old_id = "base" + hashlib.md5(json.dumps(
            {"version": 2, "appearance": APPEARANCE, "profile_image": ["Demo_1.png", 108]},
            sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:8]
        words_id = "base" + hashlib.md5(json.dumps(
            {"version": 4, "appearance": APPEARANCE, "profile_image": ["Demo_1.png", 108],
             "head": "short black hair"},
            sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:8]
        new_id = "base" + hashlib.md5(json.dumps(
            {"version": 4, "picture": hashlib.sha256(PNG).hexdigest(), "head": "short black hair"},
            sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:8]
        check("hand-derived old_id == _old_identity",
              old_id, figure_migration._old_identity(name, get_character_profile(name)))
        check("hand-derived new_id == base_identity(head='short black hair')",
              new_id, base_body.base_identity(name, head="short black hair"))
        check("old_id != new_id", old_id != new_id, True)

        refs = get_model_refs_dir(name)
        refs.mkdir(parents=True, exist_ok=True)
        (refs / f"tpose_{old_id}.png").write_bytes(PNG)
        (refs / f"tpose_{old_id}.json").write_text(json.dumps({
            "base_signature": old_id, "base_identity": old_id,
            "final_prompt": f"a full-body render, short black hair, {APPEARANCE}",
            "created_at": "2026-11-20T12:00:00+00:00",
        }), encoding="utf-8")
        (refs / f"tpose_back_{old_id}.png").write_bytes(PNG)
        (refs / f"tpose_back_{old_id}.json").write_text(json.dumps({
            "base_signature": old_id, "base_identity": old_id,
            "created_at": "2026-11-20T12:01:00+00:00",
        }), encoding="utf-8")
        mdir = get_character_dir(name) / "model3d"
        mdir.mkdir(parents=True, exist_ok=True)
        (mdir / f"{old_id}.glb").write_bytes(b"glb-stub-old-base")
        (mdir / f"{old_id}.json").write_text(json.dumps({
            "base": True, "rig": "mixamo", "signature": old_id, "format": "glb", "source": "generated",
        }), encoding="utf-8")

        pack = character_io.export_character_to_zip(name)
        check("exported ZIP non-empty", len(pack) > 0, True)

        print("[1] HEAD_STAMP_FLAG set: delete + import stamps sidecars and drops base_hairstyle")
        check("[1] delete Demo", delete_character(name), True)
        check("[1] owned hairstyle removed by delete_character", inventory.get_item(h_id), None)
        with base_body._status_lock:
            base_body._stored_base_memo.clear()
        res1 = character_io.import_character_from_zip(pack)
        check("[1] import status", res1["status"], "success")
        check("[1] owned hairstyle restored from ZIP", inventory.get_item(h_id) is not None, True)
        sidecars1 = sorted(get_model_refs_dir(name).glob(f"tpose*_{old_id}.json"))
        check("[1] two tpose*_<old>.json sidecars", len(sidecars1), 2)
        for path in sidecars1:
            meta = json.loads(path.read_text(encoding="utf-8"))
            check(f"[1] {path.name} carries new base_identity, no head key",
                  (meta.get("base_identity"), "head" in meta), (new_id, False))
        check("[1] base_hairstyle gone from profile",
              "base_hairstyle" in (get_character_profile(name) or {}), False)
        check("[1] base_signature == old_id", base_body.base_signature(name), old_id)

        print("[1b] a pack from before the words left the identity")
        for path in sidecars1:
            path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "base_identity": words_id}))
        words_pack = character_io.export_character_to_zip(name)
        for flag, want in (("", words_id), ("1", new_id)):
            set_world_setting(figure_migration.PICTURE_STAMP_FLAG, flag)
            check(f"[1b] flag {flag!r}: delete Demo", delete_character(name), True)
            with base_body._status_lock:
                base_body._stored_base_memo.clear()
            check(f"[1b] flag {flag!r}: import", character_io.import_character_from_zip(words_pack)["status"], "success")
            check(f"[1b] flag {flag!r}: identity",
                  {json.loads(p.read_text(encoding="utf-8")).get("base_identity")
                   for p in get_model_refs_dir(name).glob(f"tpose*_{old_id}.json")}, {want})
        check("[1b] base_signature == old_id", base_body.base_signature(name), old_id)

        print("[2] HEAD_STAMP_FLAG unset: delete + import leaves sidecars untouched")
        set_world_setting(figure_migration.HEAD_STAMP_FLAG, "")
        check("[2] delete Demo", delete_character(name), True)
        with base_body._status_lock:
            base_body._stored_base_memo.clear()
        res2 = character_io.import_character_from_zip(pack)
        check("[2] import status", res2["status"], "success")
        for path in sorted(get_model_refs_dir(name).glob(f"tpose*_{old_id}.json")):
            meta = json.loads(path.read_text(encoding="utf-8"))
            check(f"[2] {path.name} untouched (old_id)", meta.get("base_identity"), old_id)
        check("[2] base_hairstyle kept in profile",
              (get_character_profile(name) or {}).get("base_hairstyle"), h_id)

        print("[3] stamp raising does not fail import")
        set_world_setting(figure_migration.HEAD_STAMP_FLAG, "1")
        real_stamp = figure_migration.stamp_imported_base_head

        def boom(_n):
            raise RuntimeError("stamp boom")

        figure_migration.stamp_imported_base_head = boom
        try:
            res3 = character_io.import_character_from_zip(pack, overwrite=True)
            check("[3] import still succeeds when stamp raises", res3["status"], "success")
        finally:
            figure_migration.stamp_imported_base_head = real_stamp

        print(f"[4] old-code proof pinned to {OLD_COMMIT}")
        old_io_src = subprocess.run(["git", "-C", str(ROOT), "show", f"{OLD_COMMIT}:app/core/character_io.py"],
                                    capture_output=True, text=True, check=True).stdout
        check(f"[4] no stamp_imported_base_head in {OLD_COMMIT}:app/core/character_io.py",
              "stamp_imported_base_head" in old_io_src, False)

    if FAILS:
        print(f"\nFAIL: {', '.join(FAILS)}")
        return 1
    print("\nPASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
