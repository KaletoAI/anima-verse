#!/usr/bin/env python3
"""Buzz-cut base body for characters with put-on hair (owner decision 2026-12-07:
``app/core/base_body.py`` ``BASE_BODY_VERSION = 3``, ``BUZZ_HEAD``, ``buzz_head``,
``BUZZ_HAIR_NEGATIVE``; ``app/core/model_refs.py`` ``get_face_view_prompt``,
``face_view_drop_negative``; ``app/core/figure_migration.py``).

Usage:
    ../anima-verse/.venv/bin/python scripts/smoke_base_buzz_cut.py

Runs against a THROWAWAY storage + instance directory with a copy of the repo's
``human`` package — no real world, no hub, no server, no GPU. Network connects
are refused and counted (must end at 0).

Fixtures (template ``human-default``, female, 30, 168 cm, olive skin, green
eyes, athletic build, profile image ``<Name>_1.png`` of 108 bytes):
  ``Auburn``  hair slot {length: long, color: auburn} -> HairDeck hairstyle
              "long auburn hair" worn;
  ``Blonde``  hair slot {length: long, color: blonde} -> HairDeck hairstyle
              "long blonde hair" worn;
  ``Bald``    no hair slot values, no hairstyle owned or worn;
  ``InBody``  hair slot {length: long, color: auburn} -> ``body`` hairstyle
              "long auburn hair" worn.

EXPECTED VALUES, DERIVED BY HAND FROM THE CONSTANTS AND RULES:
  APPEARANCE = "female, 30 years old, green eyes, olive skin, average height, athletic build"
  BASE_BODY_VERSION = 3
  BUZZ_HEAD = ("a very short buzz cut, close-cropped hair about 3 mm long covering the whole scalp, "
               "natural hairline, the head shape exactly as in the image")
  BUZZ_AUBURN = ("a very short buzz cut, close-cropped auburn hair about 3 mm long covering the whole scalp, "
                 "natural hairline, the head shape exactly as in the image")
  BUZZ_BLONDE = ("a very short buzz cut, close-cropped blonde hair about 3 mm long covering the whole scalp, "
                 "natural hairline, the head shape exactly as in the image")
  BUZZ_HAIR_NEGATIVE = ("long hair, ponytail, braid, bun, fringe, bangs, wig, headscarf, hat, hood, "
                        "hair on the shoulders, hair on the back")

  [1] Version & constants:
      ``base_body.BASE_BODY_VERSION == 3``; ``base_body.BUZZ_HEAD == BUZZ_HEAD``;
      ``base_body.buzz_head("Auburn") == BUZZ_AUBURN``; without a nameable colour
      (a HairDeck hairstyle ``"a braided crown"`` with no override) ``buzz_head``
      returns ``BUZZ_HEAD`` without a colour word; a manual ``hair_colour``
      override (``"#231f1d"`` = black) wins over the text colour and yields
      ``"close-cropped black hair"``.

  [2] HairDeck character ``Auburn``:
      - Front character block (``base_character``), joined ``base_front`` prompt,
        picture-edit block (``edit_character``), ``base_prompt`` back / left /
        right (both ``picture=False`` and ``picture=True``), ``draft_prompt``
        back / left / right, ``dress_prompt(..., bald=True)`` (``_bald_edit``
        True on a meshed shape) and ``model_refs.get_face_view_prompt("Auburn")``
        all contain ``BUZZ_AUBURN`` (or its capitalised sentence in
        ``dress_prompt(..., bald=True)``) with ``"auburn"``, and none contains
        ``"bald"`` (case-insensitive).
      - Negatives of ``base_prompt`` (all four views, text and picture),
        ``draft_prompt`` and ``dress_prompt(..., bald=True)`` lack
        ``"short hair"``, ``"stubble on the scalp"`` and bare ``"hair"``, while
        keeping ``"braid"`` (and ``"long hair"``, ``"ponytail"``, ``"bun"``,
        ``"fringe"``, ``"bangs"``, ``"wig"``, ``"headscarf"``, ``"hat"``,
        ``"hood"``, ``"hair on the shoulders"``, ``"hair on the back"``).
      - ``model_refs.face_view_drop_negative("Auburn") == ("hair",)``.

  [3] No-hairstyle character ``Bald``:
      - Front block starts with ``BALD_HEAD + ", "``; back / left / right equal
        ``BASE_VIEW_PROMPTS`` (``"completely bald"``); draft equals
        ``DRAFT_PROMPTS["back"]``; face view equals ``FACE_VIEW_PROMPT_DEFAULT``
        (with ``FACE_VIEW_BALD``) and ``face_view_drop_negative("Bald") == ()``;
        negatives are ``BASE_NEGATIVE`` and ``DRAFT_NEGATIVE`` (starting with
        ``HAIR_NEGATIVE``, including ``"hair"``, ``"short hair"``,
        ``"stubble on the scalp"``).

  [4] Hair-in-body character ``InBody``:
      - Unchanged: front block starts with ``"long auburn hair, "``, front pose
        carries ``TPOSE_FRONT_HAIR_CLAUSE`` and ``HAIR_BEHIND_SHOULDERS``,
        back / left / right carry ``"long auburn hair"`` (or
        ``VIEW_HAIR_FROM_REFERENCE`` with ``picture=True``), draft carries
        ``"long auburn hair"``, negative is ``HAIRED_BASE_NEGATIVE`` /
        ``HAIRED_DRAFT_NEGATIVE``, face view carries ``FACE_VIEW_HAIR`` and
        drops ``FACE_VIEW_HAIR_NEGATIVE``.

  [5] ``base_identity`` (version 3):
      - Hand-derived MD5 over ``{"appearance": APPEARANCE, "head": head,
        "profile_image": ["<Name>_1.png", 108], "version": 3}`` matches
        ``Bald`` (``head=""``), ``Auburn`` (``head="buzz"``), ``Blonde``
        (``head="buzz"``) and ``InBody`` (``head="long auburn hair"``) — the buzz
        colour is never part of the identity (owner 2026-12-08).
      - On the same character + profile image the six head states fall into
        exactly 3 identities: bald (``""``), buzz (uncoloured, auburn, blonde and
        the ``"#231f1d"`` override all share ``"buzz"``) and hair-in-body. The
        colour still reaches the prompt (the back view names ``BUZZ_AUBURN`` vs
        ``BUZZ_BLONDE``) but not ``prompt_fingerprint``, which is EQUAL for the
        auburn and the blonde buzz (the colour word is hashed as ``BUZZ_HEAD``),
        so a colour change leaves the stored base current — no ``OLDER_PROMPTS``,
        no automatic rebuild. The fingerprint still differs bald vs buzz. A put-on hairstyle
        taken off (none worn, one owned) keeps the buzz identity — taking the hair
        off costs no new base.

  [6] Migration guards (``figure_migration``):
      - ``_old_identity`` stays frozen at version 2 (``_FROZEN_CARRY_VERSION``);
      - ``_frozen_carried`` no longer carries a pre-``c45ca39ee`` Ruling-A74a sidecar
        under ``BASE_BODY_VERSION == 3`` (the carry rule holds only at version 2;
        an old bald front must re-render as a buzz cut);
      - ``_stamp_base_head`` does not mistake a buzz-cut front prompt for a
        haired-in-body set.
"""
import hashlib
import json
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILS = []
OUTBOUND = []
PNG = b"\x89PNG\r\n\x1a\n" + b"1" * 100  # 108 bytes

APPEARANCE = "female, 30 years old, green eyes, olive skin, average height, athletic build"
BUZZ_HEAD = ("a very short buzz cut, close-cropped hair about 3 mm long covering the whole scalp, "
             "natural hairline, the head shape exactly as in the image")
BUZZ_AUBURN = ("a very short buzz cut, close-cropped auburn hair about 3 mm long covering the whole scalp, "
               "natural hairline, the head shape exactly as in the image")
BUZZ_BLONDE = ("a very short buzz cut, close-cropped blonde hair about 3 mm long covering the whole scalp, "
               "natural hairline, the head shape exactly as in the image")
BUZZ_BLACK = ("a very short buzz cut, close-cropped black hair about 3 mm long covering the whole scalp, "
              "natural hairline, the head shape exactly as in the image")
BUZZ_HAIR_NEGATIVE = ("long hair, ponytail, braid, bun, fringe, bangs, wig, headscarf, hat, hood, "
                      "hair on the shoulders, hair on the back")


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}"[:360] + ("" if ok else f" — expected {want!r}"[:360]))
    if not ok:
        FAILS.append(label)


def block_network():
    import requests

    def refuse_connect(self, *a, **kw):
        OUTBOUND.append(("socket", a))
        raise OSError("network blocked in smoke")

    def refuse_request(self, method, url, *a, **kw):
        OUTBOUND.append(("requests", method, url))
        raise OSError("network blocked in smoke")

    socket.socket.connect = refuse_connect
    requests.Session.request = refuse_request


def hand_identity(appearance: str, image_name: str, head: str, version: int = 3) -> str:
    payload = {"version": version, "appearance": appearance, "profile_image": [image_name, 108], "head": head}
    return "base" + hashlib.md5(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:8]


def main() -> int:
    block_network()
    with tempfile.TemporaryDirectory(prefix="base-buzz-cut-") as tmp:
        root = Path(tmp)
        os.environ["STORAGE_DIR"] = str(root / "world")
        os.environ["INSTANCE_DIR"] = str(root / "instance")
        os.environ["ANIMATION_CLIPS_DIR"] = str(root / "clips")
        os.environ["ANIMATION_RIG_FILE"] = str(root / "reference.fbx")
        from app.core import paths
        paths.init(root / "world")
        paths.init_instance(root / "instance")
        paths.get_config_path().write_text(json.dumps({"packages": {"enabled": "human"},
                                                       "base_body": {"skin_detail_step": False}}))
        from app.core import config
        config.load(paths.get_config_path(), instance_path=root / "instance" / "config.json")
        from app.core import db
        db.init_schema()
        shutil.copytree(ROOT / "plugins" / "human", root / "plugins" / "human")
        from app.plugins.loader import discover_packages
        discover_packages(root / "plugins", force=True)

        from app.core import (base_body, figure_build, figure_migration, garment_assembly, garment_hair, model_refs)
        from app.models import inventory
        from app.models.character import (get_character_images_dir, get_character_profile, save_character_profile)

        figure_build.request = lambda *_a, **_kw: None
        garment_assembly.schedule = lambda *_a, **_kw: None
        model_refs.schedule_outfit_render = lambda *_a, **_kw: None

        common_slots = {"skin": {"tone": "olive"}, "eyes": {"color": "green"}, "build": {"type": "athletic"}}
        specs = (
            ("Auburn", {"hair": {"length": "long", "color": "auburn"}}, "hairdeck"),
            ("Blonde", {"hair": {"length": "long", "color": "blonde"}}, "hairdeck"),
            ("Bald", {}, ""),
            ("InBody", {"hair": {"length": "long", "color": "auburn"}}, "body"),
        )
        for name, hair_slot, mode in specs:
            prof = {"template": "human-default", "gender": "female", "age": 30, "height": 168,
                    "body_slots": {**common_slots, **hair_slot}}
            check(f"create {name}", save_character_profile(name, prof, create_new=True), True)
            img_dir = get_character_images_dir(name)
            img_dir.mkdir(parents=True, exist_ok=True)
            (img_dir / f"{name}_1.png").write_bytes(PNG)
            stored = get_character_profile(name)
            stored["profile_image"] = f"{name}_1.png"
            check(f"save image {name}", save_character_profile(name, stored), True)
            if mode:
                hid = garment_hair.create_hairstyle(name, "", mode)
                check(f"{name} wears first hairstyle", garment_hair.worn_hair_id(name), hid)

        print("[1] version, BUZZ_HEAD and buzz_head colour resolution")
        check("BASE_BODY_VERSION == 3", base_body.BASE_BODY_VERSION, 3)
        check("BUZZ_HEAD constant", base_body.BUZZ_HEAD, BUZZ_HEAD)
        check("BUZZ_HAIR_NEGATIVE constant", base_body.BUZZ_HAIR_NEGATIVE, BUZZ_HAIR_NEGATIVE)
        check("buzz_head(Auburn, profile)", base_body.buzz_head("Auburn", get_character_profile("Auburn")), BUZZ_AUBURN)
        check("buzz_head(Blonde, profile)", base_body.buzz_head("Blonde", get_character_profile("Blonde")), BUZZ_BLONDE)
        uncoloured_id = garment_hair.create_hairstyle("Auburn", "a braided crown", "hairdeck")
        uncoloured_prof = {**get_character_profile("Auburn"), "equipped_mesh_pieces": {"hair": uncoloured_id}}
        check("buzz_head without nameable colour", base_body.buzz_head("Auburn", uncoloured_prof), BUZZ_HEAD)
        check("set_hair_colour override on uncoloured",
              garment_hair.set_hair_colour("Auburn", uncoloured_id, "#231f1d"), True)
        check("buzz_head with #231f1d override -> black", base_body.buzz_head("Auburn", uncoloured_prof), BUZZ_BLACK)

        print("[2] HairDeck character 'Auburn' prompts & negatives")
        auburn_prof = get_character_profile("Auburn")
        front_block = base_body.base_character("Auburn", "front", profile=auburn_prof)
        front_pose, front_neg = base_body.base_prompt("Auburn", "front", profile=auburn_prof)
        style_front = config.get_use_case_prompts("base_front", "natural", clothed=False,
                                                  character=front_block)["prompt_style"]
        full_front = config.join_style_prompt(style_front, front_pose, front_block)
        edit_block = base_body.edit_character("Auburn", profile=auburn_prof)
        check("front block has BUZZ_AUBURN", front_block, f"{BUZZ_AUBURN}, {base_body.BODY_TEXT}, {APPEARANCE}")
        check("full front contains BUZZ_AUBURN and no 'bald'",
              (BUZZ_AUBURN in full_front, "auburn" in full_front, "bald" in full_front.lower()),
              (True, True, False))
        check("edit_character(Auburn) contains BUZZ_AUBURN and no 'bald'",
              (edit_block.startswith(BUZZ_AUBURN + ", "), "bald" in edit_block.lower()),
              (True, False))

        for view in ("back", "left", "right"):
            for pic in (False, True):
                vp, vn = base_body.base_prompt("Auburn", view, profile=auburn_prof, picture=pic)
                check(f"Auburn {view} (picture={pic}) has BUZZ_AUBURN & no bald",
                      (BUZZ_AUBURN in vp, "auburn" in vp, "bald" in vp.lower()),
                      (True, True, False))
                terms = [t.strip() for t in vn.split(",")]
                check(f"Auburn {view} (picture={pic}) negative terms",
                      ("short hair" in vn, "stubble on the scalp" in vn, "hair" in terms, "braid" in terms),
                      (False, False, False, True))

        front_pic_neg = base_body.base_prompt("Auburn", "front", profile=auburn_prof, picture=True)[1]
        for label, neg in (("front text neg", front_neg), ("front picture neg", front_pic_neg)):
            terms = [t.strip() for t in neg.split(",")]
            check(f"Auburn {label}",
                  ("short hair" in neg, "stubble on the scalp" in neg, "hair" in terms, "braid" in terms),
                  (False, False, False, True))

        for view in ("back", "left", "right"):
            dp, dn = base_body.draft_prompt("Auburn", view, profile=auburn_prof)
            dterms = [t.strip() for t in dn.split(",")]
            check(f"Auburn draft {view} has BUZZ_AUBURN & no bald",
                  (BUZZ_AUBURN in dp, "auburn" in dp, "bald" in dp.lower()),
                  (True, True, False))
            check(f"Auburn draft {view} negative",
                  ("short hair" in dn, "stubble on the scalp" in dn, "hair" in dterms, "braid" in dterms),
                  (False, False, False, True))

        coat = inventory.add_item(name="Coat", category="outfit_piece", prompt_fragment="a wool coat",
                                  outfit_piece={"slots": ["outer"], "mesh_mode": "in_body"})["id"]
        check("_bald_edit True on meshed shape for Auburn",
              base_body._bald_edit("Auburn", auburn_prof, meshed=True), True)
        dressed_p, dressed_n = base_body.dress_prompt("Auburn", "front", pieces={"outer": coat}, items=[],
                                                      profile=auburn_prof, bald=True, text="they now wear a wool coat")
        cap_buzz = BUZZ_AUBURN[:1].upper() + BUZZ_AUBURN[1:] + "."
        d_terms = [t.strip() for t in dressed_n.split(",")]
        check("dress_prompt(bald=True) closes with capitalised BUZZ_AUBURN & no bald",
              (dressed_p.endswith(" " + cap_buzz), "bald" in dressed_p.lower()),
              (True, False))
        check("dress_prompt(bald=True) negative lacks short hair/stubble/bare hair, keeps braid",
              ("short hair" in dressed_n, "stubble on the scalp" in dressed_n,
               "hair" in d_terms, "braid" in d_terms),
              (False, False, False, True))

        face_p = model_refs.get_face_view_prompt("Auburn")
        check("face view prompt has BUZZ_AUBURN & no bald",
              (BUZZ_AUBURN in face_p, "auburn" in face_p, "bald" in face_p.lower()),
              (True, True, False))
        check("face view drop negative drops bare 'hair'", model_refs.face_view_drop_negative("Auburn"), ("hair",))

        print("[3] No-hairstyle character 'Bald' keeps bald texts & negatives")
        bald_prof = get_character_profile("Bald")
        check("Bald front block", base_body.base_character("Bald", "front", profile=bald_prof),
              f"{base_body.BALD_HEAD}, {base_body.BODY_TEXT}, {APPEARANCE}")
        check("Bald edit_character", base_body.edit_character("Bald", profile=bald_prof),
              f"{base_body.BALD_HEAD}, the same face and body as the person in the picture, natural matte look")
        for view in ("back", "left", "right"):
            vp, vn = base_body.base_prompt("Bald", view, profile=bald_prof)
            check(f"Bald {view} == BASE_VIEW_PROMPTS", vp, base_body.BASE_VIEW_PROMPTS[view])
            check(f"Bald {view} negative == BASE_NEGATIVE", vn, base_body.BASE_NEGATIVE)
        bd_p, bd_n = base_body.draft_prompt("Bald", "back", profile=bald_prof)
        check("Bald back draft == DRAFT_PROMPTS['back']", bd_p, base_body.DRAFT_PROMPTS["back"])
        check("Bald draft negative == DRAFT_NEGATIVE", bd_n, base_body.DRAFT_NEGATIVE)
        check("Bald face view == FACE_VIEW_PROMPT_DEFAULT",
              model_refs.get_face_view_prompt("Bald"), model_refs.FACE_VIEW_PROMPT_DEFAULT)
        check("Bald face drop negative == ()", model_refs.face_view_drop_negative("Bald"), ())

        print("[4] Hair-in-body character 'InBody' is unchanged")
        inbody_prof = get_character_profile("InBody")
        check("InBody front block", base_body.base_character("InBody", "front", profile=inbody_prof),
              f"long auburn hair, {base_body.BODY_TEXT}, {APPEARANCE}")
        ib_front, ib_neg = base_body.base_prompt("InBody", "front", profile=inbody_prof)
        check("InBody front pose has chest + behind shoulders, no buzz/bald",
              (model_refs.TPOSE_FRONT_HAIR_CLAUSE in ib_front, base_body.HAIR_BEHIND_SHOULDERS in ib_front,
               "buzz" in ib_front.lower(), "bald" in ib_front.lower()),
              (True, True, False, False))
        check("InBody negative == HAIRED_BASE_NEGATIVE", ib_neg, base_body.HAIRED_BASE_NEGATIVE)
        ib_back = base_body.base_prompt("InBody", "back", profile=inbody_prof)[0]
        check("InBody back carries hair text, no buzz/bald",
              ("long auburn hair" in ib_back, "buzz" in ib_back.lower(), "bald" in ib_back.lower()),
              (True, False, False))
        ib_face = model_refs.get_face_view_prompt("InBody")
        check("InBody face view keeps hair",
              (model_refs.FACE_VIEW_HAIR in ib_face, model_refs.face_view_drop_negative("InBody")),
              (True, model_refs.FACE_VIEW_HAIR_NEGATIVE))

        print("[5] base_identity: bald vs buzz vs hair-in-body, the buzz colour only in the prompt (version 3)")
        check("Bald identity matches v3 hand formula",
              base_body.base_identity("Bald", profile=bald_prof),
              hand_identity(APPEARANCE, "Bald_1.png", "", version=3))
        check("Auburn identity matches v3 hand formula",
              base_body.base_identity("Auburn", profile=auburn_prof),
              hand_identity(APPEARANCE, "Auburn_1.png", "buzz", version=3))
        check("Blonde identity matches v3 hand formula",
              base_body.base_identity("Blonde", profile=get_character_profile("Blonde")),
              hand_identity(APPEARANCE, "Blonde_1.png", "buzz", version=3))
        check("InBody identity matches v3 hand formula",
              base_body.base_identity("InBody", profile=inbody_prof),
              hand_identity(APPEARANCE, "InBody_1.png", "long auburn hair", version=3))

        # Compare all head modes on one character ("Auburn") so only head varies:
        as_bald = {**auburn_prof, "equipped_mesh_pieces": {}}
        blonde_on_auburn = garment_hair.create_hairstyle("Auburn", "long blonde hair", "hairdeck")
        as_blonde = {**auburn_prof, "equipped_mesh_pieces": {"hair": blonde_on_auburn}}
        plain_uncol = garment_hair.create_hairstyle("Auburn", "a braided crown", "hairdeck")
        as_uncol = {**auburn_prof, "equipped_mesh_pieces": {"hair": plain_uncol}}
        body_on_auburn = garment_hair.create_hairstyle("Auburn", "long auburn hair", "body")
        as_body = {**auburn_prof, "equipped_mesh_pieces": {"hair": body_on_auburn}}
        ids = {
            "bald": base_body.base_identity("Auburn", profile=auburn_prof, head=""),
            "buzz_uncol": base_body.base_identity("Auburn", profile=as_uncol),
            "buzz_auburn": base_body.base_identity("Auburn", profile=auburn_prof),
            "buzz_blonde": base_body.base_identity("Auburn", profile=as_blonde),
            "buzz_override_black": base_body.base_identity("Auburn", profile=uncoloured_prof),
            "in_body": base_body.base_identity("Auburn", profile=as_body),
        }
        check("6 head states -> 3 identities (bald, buzz, in body)", len(set(ids.values())), 3)
        check("every buzz colour shares one identity",
              {ids["buzz_uncol"], ids["buzz_blonde"], ids["buzz_override_black"]}, {ids["buzz_auburn"]})
        check("bald / buzz / in body distinct",
              len({ids["bald"], ids["buzz_auburn"], ids["in_body"]}), 3)
        check("the buzz colour reaches the prompt (back view auburn / blonde)",
              (BUZZ_AUBURN in base_body.base_prompt("Auburn", "back", profile=auburn_prof)[0],
               BUZZ_BLONDE in base_body.base_prompt("Auburn", "back", profile=as_blonde)[0]), (True, True))
        check("the buzz colour stays out of the prompt fingerprint (auburn == blonde)",
              base_body.prompt_fingerprint("Auburn", profile=auburn_prof, picture=False),
              base_body.prompt_fingerprint("Auburn", profile=as_blonde, picture=False))
        check("the fingerprint still tells bald from buzz",
              base_body.prompt_fingerprint("Auburn", profile=auburn_prof, picture=False)
              != base_body.prompt_fingerprint("Bald", profile=bald_prof, picture=False), True)
        # the put-on hairstyle taken off: the owned one keeps the buzz cut (no new base for taking the hair off)
        check("hair taken off keeps the buzz identity", base_body.base_identity("Auburn", profile=as_bald),
              ids["buzz_auburn"])

        print("[6] figure_migration frozen carry (v2) & buzz prompt guard")
        old_v2 = "base" + hashlib.md5(json.dumps(
            {"version": 2, "appearance": APPEARANCE, "profile_image": ["InBody_1.png", 108]},
            sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:8]
        check("_old_identity frozen at version 2",
              figure_migration._old_identity("InBody", inbody_prof), old_v2)
        carried_meta = {
            "base_identity": "basedeadbeef",
            "reference_images": {"input_reference_image_1": "InBody_1.png"},
            "final_prompt": f"a full-body render, {APPEARANCE}, extra dropped clause",
        }
        # version 3 re-renders every front: the c45ca39ee carry-over (which would keep an old bald front) stops
        check("_frozen_carried stops under BASE_BODY_VERSION == 3",
              figure_migration._frozen_carried(carried_meta, APPEARANCE, "InBody_1.png"), False)
        refs = model_refs.get_model_refs_dir("InBody")
        refs.mkdir(parents=True, exist_ok=True)
        (refs / f"tpose_{old_v2}.png").write_bytes(PNG)
        (refs / f"tpose_{old_v2}.json").write_text(json.dumps({
            "base_signature": old_v2, "base_identity": old_v2,
            "final_prompt": f"a full-body render, {BUZZ_AUBURN}, {APPEARANCE}",
            "created_at": "2026-12-07T10:00:00+00:00",
        }), encoding="utf-8")
        inbody_with_legacy = {**inbody_prof, "base_hairstyle": garment_hair.worn_hair_id("InBody")}
        save_character_profile("InBody", inbody_with_legacy)
        check("_stamp_base_head skips buzz-cut prompt (not mistaken for haired-in-body)",
              figure_migration._stamp_base_head("InBody"), None)
        check("buzz-cut sidecar untouched",
              json.loads((refs / f"tpose_{old_v2}.json").read_text(encoding="utf-8"))["base_identity"], old_v2)

    check("outbound attempts", len(OUTBOUND), 0)
    if FAILS:
        print(f"\nFAIL ({len(FAILS)}): {', '.join(FAILS)}")
        return 1
    print("\nPASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
