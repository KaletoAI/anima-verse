#!/usr/bin/env python3
"""Head plain-body sets of owned hairstyles stay stored across automatic collects (decision E2, 2026-11-28;
Ruling 5a "Reuse, not rebuild": app/core/garment_hair.py, app/core/base_body.py, app/core/artefact_graph.py,
app/core/outfit_cache_gc.py, app/core/figure.py).

Usage:
    ./.venv/bin/python scripts/smoke_head_base_gc.py

Throwaway storage + instance directory with a copy of the repo's ``human`` package; no server, no hub, no LLM,
no GPU, no renders (network blocked, image service / builds / assemblies stubbed). Every cache file is aged 11 min
past ``artefact_graph.GRACE_S`` (10 min).

Fixture & hand-derived verdicts:
  Humanoid ``Demo`` (template ``human-default``, female, 30, 168 cm, olive skin, green eyes, athletic build,
  profile image ``Demo_1.png`` of 108 bytes → ``base_appearance`` =
  "female, 30 years old, green eyes, olive skin, average height, athletic build").
  Owned hairstyles:
    H1: mode ``body``,     description ``"short black hair"``, name ``"Short black hair"`` (first → WORN)
    H3: mode ``hairdeck``, description ``"braided blonde hair"``, name ``"Braided blonde hair"`` (owned, unworn)
  Owned heads (``garment_hair.owned_heads``):
    H1 (mode ``body``) → ``"short black hair"``; H3 (mode ``hairdeck``) → its buzz-cut head ``"buzz:blonde"``
    (owner decision 2026-12-07: put-on hair stands on the 3 mm buzz cut in its colour, the colour named from
    "braided blonde hair") ⇒ ``{"short black hair", "buzz:blonde"}``.
    ``owned_head_names`` ⇒ ``{"short black hair": ["Short black hair"], "buzz:blonde": ["Braided blonde hair"]}``.
  Base sets on disk (each ``model_refs/tpose_<sig>.png`` + ``.json`` with ``base_signature`` & ``base_identity``,
  plus ``model3d/<sig>.glb`` + ``.json``):
    B1 = ``base_identity("Demo", head="short black hair")`` — current base (H1 worn), ``roots.base == B1``
    B0 = ``base_identity("Demo", head="buzz:blonde")``      — head of owned H3, ``roots.head_bases == {B0}``
    B9 = ``base_identity("Demo", head="long red hair")``    — no owned hairstyle has this head
  Dependents on B0:
    OB0 = ``"ob000000b0"`` (``model3d/ob000000b0.glb`` + ``.json`` with ``outfit_body`` naming ``base_signature: B0``
          and ``built_for: "aaaaaaaaaaaa"``)
    BF0 = ``garments/bodies/ob000000b0/dress_<F0>.glb`` + ``.json`` (body fit on OB0 of held own-mesh ``dress``,
          whose current base B1 also has accepted fit ``dress_<F1>.glb`` newer than ``dress_<F0>.glb``)
    TX0 = ``model3d/texture/tex0000000000b0.glb`` + ``.json`` (``base_signature: B0``)

  [1] ``analyse("Demo", automatic=True)``:
      - B1 (refs + meshes): ``reachable=True, reason="current base", protected=""``
      - B0 (refs + meshes): ``reachable=False, reason=STORED_NOT_NEEDED, protected="stored"``
      - B9 (refs + meshes): ``reachable=False, reason="older base", protected=""``
      - OB0: ``reachable=False, reason=STORED_NOT_NEEDED, protected="stored"``
      - BF0 (body fit on OB0): ``reachable=False, reason="body gone", protected="stored"``
      - TX0 (texture on B0): ``reachable=False, reason=STORED_NOT_NEEDED, protected="stored"``
      - ``garment:dress_<F0>`` (clothing fit on B0's model): ``reachable=False, reason=STORED_NOT_NEEDED, protected="stored"``
      ``collect_quietly("Demo", "base model generated")`` deletes B9's 4 files only and keeps B1, B0, OB0, BF0, TX0, F0.
  [2] ``analyse("Demo", explicit=True, automatic=False)``:
      - B0, OB0, BF0, TX0, ``garment:dress_<F0>`` are ``reachable=False`` and ``protected == ""`` (a person's collect
        removes them).
  [3] H3 deleted from inventory (only H1 remains → ``owned_heads == {"short black hair"}``, ``head_bases == set()``):
      - B0 and OB0 are judged ``reachable=False, reason="older base"`` (unprotected even with ``automatic=True``).
  [4] ``compute_roots`` with ``base_body.stored_head_bases`` patched to raise:
      - ``roots.head_bases is None``; B1 is ``(True, "current base")``; B0, B9 and OB0 are ``(True, "base unknown")``.
  [5] ``figure.stored("Demo")`` (with H3 owned) holds a ``kind == "base"`` entry for B0 with
      ``hairstyles == ["Braided blonde hair"]``, ``reason == "Plain body of another owned hairstyle"``,
      ``unneeded == True``, ``deletable == False``, ``refusal == "head_base"``; ``stored_unneeded`` lists B0 with
      ``kind == "base"``; ``delete_stored("Demo", B0)`` raises ``LookupError(figure.HEAD_BASE_KEPT)``.
  [6] Old-code proof pinned to ``7f17a52ee``: ``git show 7f17a52ee:app/core/artefact_graph.py`` contains no
      ``head_bases`` and its base-node judgement branch has only ``"current base"``, ``"older base"`` and
      ``"base unknown"``.
"""
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BEFORE = "7f17a52ee"
FAILS = []
AGED_S = 11 * 60
PNG = b"\x89PNG\r\n\x1a\n" + b"1" * 100


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}"[:400] + ("" if ok else f" — expected {want!r}"[:400]))
    if not ok:
        FAILS.append(label)


def touch(path: Path, data=b"x" * 32, *, age_s: float = AGED_S) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode("utf-8"))
    when = time.time() - age_s
    os.utime(path, (when, when))
    return path


def write_base_set(char_dir: Path, sig: str, model_tag: bytes) -> list[Path]:
    refs = char_dir / "model_refs"
    meshes = char_dir / "model3d"
    sidecar = {"base_signature": sig, "base_identity": sig, "created_at": "2026-11-28T12:00:00+00:00"}
    return [
        touch(refs / f"tpose_{sig}.png", PNG),
        touch(refs / f"tpose_{sig}.json", sidecar),
        touch(meshes / f"{sig}.glb", model_tag),
        touch(meshes / f"{sig}.json", {"base_signature": sig}),
    ]


def main() -> int:
    def refuse_connect(*_a, **_kw):
        raise OSError("network blocked in smoke")

    socket.socket.connect = refuse_connect

    with tempfile.TemporaryDirectory(prefix="head-base-gc-") as tmp:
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

        from app.core import artefact_graph as ag, base_body, figure, figure_build, garment_assembly, garment_hair
        from app.core import garment_store as gs
        from app.imagegen import service
        from app.models import inventory
        from app.models.character import (get_character_dir, get_character_images_dir,
                                          get_character_profile, save_character_profile)

        figure_build.request = lambda *_a, **_kw: None
        garment_assembly.schedule = lambda *_a, **_kw: None
        service.get_image_service = lambda *_a, **_kw: types.SimpleNamespace()

        name = "Demo"
        profile = {
            "template": "human-default", "gender": "female", "age": 30, "height": 168,
            "body_slots": {"skin": {"tone": "olive"}, "eyes": {"color": "green"},
                           "build": {"type": "athletic"},
                           "hair": {"length": "short", "color": "black"}},
        }
        check("create Demo", save_character_profile(name, profile, create_new=True), True)
        touch(get_character_images_dir(name) / "Demo_1.png", PNG)
        stored_prof = get_character_profile(name)
        stored_prof["profile_image"] = "Demo_1.png"
        check("save profile image", save_character_profile(name, stored_prof), True)

        h1 = garment_hair.create_hairstyle(name, "short black hair", "body")
        h3 = garment_hair.create_hairstyle(name, "braided blonde hair", "hairdeck")
        h3_name = inventory.get_item(h3)["name"]
        check("H1 worn, H3 name", (garment_hair.worn_hair_id(name), h3_name), (h1, "Braided blonde hair"))
        check("owned_heads", garment_hair.owned_heads(name), {"short black hair", "buzz:blonde"})
        check("owned_head_names", garment_hair.owned_head_names(name),
              {"short black hair": ["Short black hair"], "buzz:blonde": ["Braided blonde hair"]})

        B1 = base_body.base_identity(name, head="short black hair")
        B0 = base_body.base_identity(name, head="buzz:blonde")
        B9 = base_body.base_identity(name, head="long red hair")
        check("distinct base identities", len({B1, B0, B9}), 3)

        cdir = get_character_dir(name)
        b1_files = write_base_set(cdir, B1, b"glb-b1")
        b0_files = write_base_set(cdir, B0, b"glb-b0")
        b9_files = write_base_set(cdir, B9, b"glb-b9")
        with base_body._status_lock:
            base_body._stored_base_memo.clear()

        check("stored_head_bases", base_body.stored_head_bases(name), {B1, B0})
        check("current base_signature is B1", base_body.base_signature(name), B1)

        # Outfit body, texture, garment fit and body fit on B0.
        OB0 = "ob000000b0"
        TX0 = "tex0000000000b0"
        ob_rec = {"outfit_body": {"body_id": OB0, "shape_key": OB0, "base_signature": B0,
                                  "built_for": "aaaaaaaaaaaa"}}
        ob0_files = [
            touch(cdir / "model3d" / f"{OB0}.glb", b"glb-ob0"),
            touch(cdir / "model3d" / f"{OB0}.json", ob_rec),
        ]
        tx0_files = [
            touch(cdir / "model3d" / "texture" / f"{TX0}.glb", b"glb-tx0"),
            touch(cdir / "model3d" / "texture" / f"{TX0}.json",
                  {"texture_signature": TX0, "base_signature": B0}),
        ]
        dress = inventory.add_item(
            name="Dress", category="outfit_piece", item_id="dress", prompt_fragment="a blue dress",
            outfit_piece={"slots": ["top"], "covers": [], "outfit_types": ["casual"], "mesh_mode": "own_mesh"},
        )["id"]
        inventory.add_to_inventory(name, dress)
        prof_now = get_character_profile(name)
        b0_imgs = {"front": hashlib.sha256(PNG).hexdigest(), "back": ""}
        f0 = gs.edit_fsig_on(name, dress, "clothing", prof_now, bsig=B0, base_images=b0_imgs)
        f1 = gs.garment_fsig(name, dress)
        sha0 = base_body.base_model_sha256(name, B0)
        sha1 = base_body.base_model_sha256(name, B1)
        gf0_files = [
            touch(gs.garment_path(name, dress, f0, "fit"), b"fit-b0", age_s=2 * AGED_S),
            touch(gs.garment_path(name, dress, f0, "fit").with_suffix(".json"),
                  {"accepted": True, "item_id": dress, "fsig": f0, "body_id": B0,
                   "base_signature": B0, "base_model_sha256": sha0}, age_s=2 * AGED_S),
        ]
        touch(gs.garment_path(name, dress, f1, "fit"), b"fit-b1", age_s=AGED_S)
        touch(gs.garment_path(name, dress, f1, "fit").with_suffix(".json"),
              {"accepted": True, "item_id": dress, "fsig": f1, "body_id": B1,
               "base_signature": B1, "base_model_sha256": sha1}, age_s=AGED_S)
        bf0_files = [
            touch(gs.garment_path(name, dress, f0, "fit", body=OB0), b"bf-ob0"),
            touch(gs.garment_path(name, dress, f0, "fit", body=OB0).with_suffix(".json"),
                  {"accepted": True, "item_id": dress, "fsig": f0, "body_id": OB0, "base_signature": B0}),
        ]

        # [1] Automatic analysis & collect_quietly.
        print("[1] analyse(automatic=True) keeps head base B0 and everything on it")
        a1 = ag.analyse(name, automatic=True)
        check("[1] roots.head_bases", a1.roots.head_bases, {B0})
        by_kind_key = {(n.kind, n.category, n.key): (n.reachable, n.reason, n.protected) for n in a1.nodes}
        for cat in ("refs", "meshes"):
            check(f"[1] B1 {cat}", by_kind_key[("base", cat, B1)], (True, "current base", ""))
            check(f"[1] B0 {cat}", by_kind_key[("base", cat, B0)], (False, ag.STORED_NOT_NEEDED, ag.STORED))
            check(f"[1] B9 {cat}", by_kind_key[("base", cat, B9)], (False, "older base", ""))
        check("[1] OB0 on B0", by_kind_key[("body", "meshes", OB0)], (False, ag.STORED_NOT_NEEDED, ag.STORED))
        check("[1] body fit on OB0", by_kind_key[("body_fit", "body_fits", f"bodyfit:{OB0}:{dress}_{f0}")],
              (False, "body gone", ag.STORED))
        check("[1] texture on B0", by_kind_key[("texture", "textures", f"texture:{TX0}")],
              (False, ag.STORED_NOT_NEEDED, ag.STORED))
        check("[1] garment fit on B0", by_kind_key[("garment", "garments", f"garment:{dress}_{f0}")],
              (False, ag.STORED_NOT_NEEDED, ag.STORED))

        quiet = ag.collect_quietly(name, "base model generated")
        check("[1] collect_quietly deletes B9 only", quiet["deleted_files"], 4)
        check("[1] B9 gone", [p.exists() for p in b9_files], [False] * 4)
        check("[1] B1+B0+OB0+BF0+TX0+F0 kept",
              all(p.exists() for p in b1_files + b0_files + ob0_files + bf0_files + tx0_files + gf0_files), True)
        b9_files = write_base_set(cdir, B9, b"glb-b9")

        # [2] Explicit person-started analysis & collect.
        print("[2] analyse(explicit=True, automatic=False) leaves B0 and OB0 unprotected")
        a2 = ag.analyse(name, explicit=True, automatic=False)
        by2 = {(n.kind, n.category, n.key): (n.reachable, n.reason, n.protected) for n in a2.nodes}
        for cat in ("refs", "meshes"):
            check(f"[2] B0 {cat}", by2[("base", cat, B0)], (False, ag.STORED_NOT_NEEDED, ""))
        check("[2] OB0 unprotected", by2[("body", "meshes", OB0)], (False, ag.STORED_NOT_NEEDED, ""))
        check("[2] BF0 unprotected", by2[("body_fit", "body_fits", f"bodyfit:{OB0}:{dress}_{f0}")],
              (False, "body gone", ""))
        check("[2] TX0 unprotected", by2[("texture", "textures", f"texture:{TX0}")],
              (False, ag.STORED_NOT_NEEDED, ""))
        check("[2] garment F0 unprotected", by2[("garment", "garments", f"garment:{dress}_{f0}")],
              (False, ag.STORED_NOT_NEEDED, ""))

        # [5] Figure tab's stored list, stored_unneeded and delete_stored refusal (checked while H3 is owned).
        print("[5] figure.stored / stored_unneeded / delete_stored for head base B0")
        entries = [e for e in figure.stored(name) if e["kind"] == "base"]
        check("[5] one base entry B0", [e["key"] for e in entries], [B0])
        if entries:
            e0 = entries[0]
            check("[5] hairstyles/deletable/refusal/unneeded/reason",
                  (e0.get("hairstyles"), e0["deletable"], e0["refusal"], e0["unneeded"], e0["reason"]),
                  ([h3_name], False, "head_base", True, "Plain body of another owned hairstyle"))
        unneeded = [e for e in figure.stored_unneeded(name) if e["kind"] == "base"]
        check("[5] stored_unneeded base B0", [e["key"] for e in unneeded], [B0])
        try:
            figure.delete_stored(name, B0)
            got_err = ("deleted", "")
        except LookupError as exc:
            got_err = ("LookupError", str(exc))
        check("[5] delete_stored refuses B0 with HEAD_BASE_KEPT", got_err, ("LookupError", figure.HEAD_BASE_KEPT))

        # [4] stored_head_bases raising -> head_bases is None, non-current bases kept as "base unknown".
        print("[4] stored_head_bases error keeps B0 and B9 as base unknown")
        real_shb = base_body.stored_head_bases

        def broken_shb(*_a, **_kw):
            raise RuntimeError("head bases unreadable")

        base_body.stored_head_bases = broken_shb
        try:
            roots4 = ag.compute_roots(name)
            check("[4] head_bases is None", roots4.head_bases, None)
            a4 = ag.analyse(name, roots=roots4, automatic=True)
            by4 = {(n.kind, n.category, n.key): (n.reachable, n.reason) for n in a4.nodes}
            check("[4] B1 stays current base", by4[("base", "refs", B1)], (True, "current base"))
            check("[4] B0 base unknown + reachable", by4[("base", "refs", B0)], (True, "base unknown"))
            check("[4] B9 base unknown + reachable", by4[("base", "refs", B9)], (True, "base unknown"))
            check("[4] OB0 base unknown + reachable", by4[("body", "meshes", OB0)], (True, "base unknown"))
            check("[4] TX0 base unknown + reachable", by4[("texture", "textures", f"texture:{TX0}")],
                  (True, "base unknown"))
        finally:
            base_body.stored_head_bases = real_shb

        # [3] Removing H3 -> B0 is no longer an owned head's base -> "older base".
        print("[3] H3 removed -> B0 becomes older base")
        check("[3] delete H3", inventory.delete_item(h3), True)
        a3 = ag.analyse(name, automatic=True)
        by3 = {(n.kind, n.category, n.key): (n.reachable, n.reason, n.protected) for n in a3.nodes}
        check("[3] B0 older base, not protected", by3[("base", "refs", B0)], (False, "older base", ""))
        check("[3] OB0 older base, not protected", by3[("body", "meshes", OB0)], (False, "older base", ""))

        # Explicit collect removes everything non-current now.
        rep = ag.collect(name, explicit=True, automatic=False, reason="manual cleanup")
        check("[2/3] explicit collect keeps B1, removes B0/B9/OB0",
              (all(p.exists() for p in b1_files),
               any(p.exists() for p in b0_files + b9_files + ob0_files + bf0_files + tx0_files + gf0_files),
               rep["aborted"]),
              (True, False, ""))

    # [6] Old-code proof pinned to 7f17a52ee.
    print(f"[6] old-code proof pinned to {BEFORE}")
    old_src = subprocess.run(["git", "show", f"{BEFORE}:app/core/artefact_graph.py"],
                             cwd=ROOT, capture_output=True, text=True, check=True).stdout
    check(f"[6] {BEFORE} has no head_bases", "head_bases" in old_src, False)
    base_block = re.search(r"# 2\. Base bodies\.(.*?)# 3\. Outfit bodies", old_src, re.S)
    reasons = set(re.findall(r'"([^"]+)"', base_block.group(1))) if base_block else set()
    check(f"[6] {BEFORE} base reasons only current/older/unknown",
          reasons - {"base"}, {"current base", "older base", "base unknown"})

    print("ALL OK" if not FAILS else f"FAILED ({len(FAILS)}): {', '.join(FAILS)}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
