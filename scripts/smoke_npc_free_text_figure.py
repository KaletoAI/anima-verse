#!/usr/bin/env python3
"""Temporary NPCs on the base-body pipeline (Ruling A13b, plan
development_instructions/plan-temp-npc-base-body.md P1/P2/P1.5): a free-text
wardrobe (template npc-temporary: outfit_description + outfit_worn, no outfit
items) stands on ONE meshed shape when dressed and on the plain body when
undressed; its first hairstyle is always in the body; the artefact GC keeps the
dressed figure of an undressed NPC.

Usage:
    ./.venv/bin/python scripts/smoke_npc_free_text_figure.py

Runs against a THROWAWAY storage + instance directory (paths.init before any
world-DB import, ANIMATION_CLIPS_DIR redirected) — no world, no hub, no GPU.

Stubs: base_body.base_signature -> "base0123abcd" (BSIG) for "Npc A" and
"base89abcdef" (BSIG_B) for "Npc B" (no base body is rendered here);
base_body.dressed_views -> ("front", "back"); base_body.side_views_dressed ->
False. Templates are the REAL shipped ones (npc-temporary; for the animal case
a profile whose template does not exist is not used — the animal check stubs
model_refs.is_humanoid instead).

Expected, derived by hand from the plan:

[1] is_base_pipeline: the temp NPC (humanoid template) True — A13a is gone;
    a non-humanoid (is_humanoid False) False.
[2] Dressed NPC (outfit_worn True, text TEXT, no pieces):
    worn_sets.free_text True; shape_inputs ==
      {"free_text": True, "views": "dressed_reference" (user 2026-12-08 / 2026-12-09: every shape's views are made
       from a dressed picture), "version": figure.SHAPE_VERSION, "base_signature": BSIG,
       "base_variant": "rigged", "hair_in_body": False (no hairstyle worn),
       "side_views": False, "dress_text": {"front": "they now wear " + TEXT,
       "back": "they now wear " + TEXT}}
    (dress_text: "wearing: <text>" minus its prefix; outfit_variant({}) is
    "rigged"); shape_key == "ob" + first 8 hex of sha256 over that dict's
    canonical JSON; is_plain False; the wanted Figure has free_text True and
    as_dict()["free_text"] is True.
[3] Undressed: outfit_worn False and the select string "false" both give
    free_text False and shape_key == BSIG (the plain body); as_dict has no
    "free_text" key. An empty outfit text with outfit_worn True: also plain.
[4] Another text -> another shape key; the same text on "Npc B" (BSIG_B) ->
    another key (the base signature is part of the inputs).
[5] Item characters (no free-text wardrobe): a character with a full template
    and NO pieces: free_text False, shape_key == BSIG, shape_inputs carries
    views "dressed_reference" and has no "free_text" key. The same for a DRESSED human-default
    character: that template has no outfit system either (a free-text wardrobe),
    but it is no temporary NPC — free_text False, plain; and its structured
    leftovers still sign (outfit_signature_raw of {"top": "x"} is not the text).
[6] Delivered before the shape is built (_shape_stored False): delivered
    shape == BSIG, delivered.free_text False, left_out[FREE_TEXT_KEY] ==
    LEFT_OFF_SHAPE; pending_changes holds ONE row with key FREE_TEXT_KEY,
    wanted "in_body", delivered "left_out". With the shape stored
    (_shape_stored True): delivered shape == wanted shape, free_text True,
    no FREE_TEXT_KEY row.
[7] Hair: ensure_hairstyle for the NPC returns "" and mints nothing (a temporary NPC has no hairstyles, user
    ruling 2026-12-08); for a full-template character it calls create_hairstyle with mode "" (the world default).
[8] GC: model_refs.free_text_dressed_signature of the UNDRESSED NPC equals
    the mesh signature of the DRESSED profile (outfit_signature of "wearing:
    TEXT" + mesh_variant), differs from the undressed worn signature, and
    artefact_graph._current_textures predicts the dressed shape key of [2]
    for it (shapes contains it) while the profile is undressed.
[9] Structured leftovers (Fable review S1/S2): a free-text wardrobe with equipped_pieces {"top": "ghost_item"} and
    equipped_items ["x"] still stands on the free-text shape (worn_sets.free_text True, pieces {}), the same key as
    [2]; its outfit_signature_raw is "wearing: " + TEXT dressed and differs undressed — the leftovers sign nothing.
    A worn body hairstyle (hair_mode "body") puts hair_in_body True into the inputs: another key than [2].
[10] At the consumer: a STORED npc-temporary NPC with those leftovers — current_outfit_state's signature dressed
    equals free_text_dressed_signature of its undressed profile, and undressed it is another one.
[11] Hair without a species slot (user report 2026-12-07: the NPC's plain body came out bald, because the
    npc-temporary template carries no species body slots and create_hairstyle refused "No hair slot"): REAL
    ensure_hairstyle on a stored NPC whose character_appearance is "heavy-set, close-cropped grey hair, weathered
    face" mints ONE hairstyle, worn, mode "body", body_slot "", description "close-cropped grey hair" (the only
    clause naming hair); base_body.hair_text gives that text, hair_in_body is True, hair_behind_shoulders False
    ("close-cropped" is no length word -> no class). An NPC with "long braided black hair" -> hair_behind_shoulders
    True ("long" is a class from medium up). An NPC whose appearance names no hair -> "" and nothing minted (bald).
    A full-template character without a hair slot still raises (not humanoid-with-slot, not an NPC).
    REPLACED 2026-12-08 (user: "a temporary NPC has no extra hair — it is in the description"): [11] now reads the
    hair FIELD `hair_appearance` (npc_hair.HAIR_FIELD), no hairstyle is ever minted:
    "Npc H" with hair_appearance "close-cropped grey hair": ensure_hairstyle "" and hairstyles [];
    create_hairstyle raises ValueError; hair_mode "body", hair_in_body True, body_hair_text / base_body.hair_text /
    base_body.base_head all "close-cropped grey hair"; hair_behind_shoulders False; worn_hair_id "" even with a stale
    equipped_mesh_pieces {"hair": "x"}. The prompts: picture_head of the front holds no BALD_HEAD (the picture
    shows the hair), the back view's base_prompt names "close-cropped grey hair" and not "bald". owned_heads is
    {"close-cropped grey hair"} (Fable S6: the GC keeps only that plain body); npc_assets.figure_inputs differs when
    only the field changes (Fable S1: a Hair edit re-queues the finishing job like an outfit edit). "Npc L" with "long braided black hair": hair_behind_shoulders True.
    "Npc K" with "bald": hair_mode "", base_head "" (bald). "Npc E" with an EMPTY field: the same as bald.
    A full-template character without a hair slot still raises.
[12] Extraction (npc_hair.extract_hair, hand-derived from its clause rule — face_appearance first, then
    character_appearance; a clause counts when a head-hair word is left after cutting facial/body hair):
    a) face "{gender}, {age} years old, square jaw, short grey hair, brown eyes", appearance "heavy-set, short grey
       hair" -> "short grey hair" (the {placeholder} clause is dropped, the duplicate counted once);
    b) face "oval face, sleek black bob, green eyes" -> "sleek black bob" (no word "hair");
    c) appearance "full red beard, bushy eyebrows" -> "" (facial hair only);
    d) face "shaved head, grey stubble" -> "bald"; e) face "long blonde braids", appearance "freckles, a high
       ponytail" -> "long blonde braids, a high ponytail".
    Fable review 2026-12-08 — "and"/"with" parts naming only other features go, the words bob/bun/curls/locks/
    fringe/bangs count only in face_appearance, hair accessories are no hair:
    f) appearance "always locks the door behind her, short black hair" -> "short black hair";
    g) appearance "a shawl with a long fringe" -> ""; h) appearance "eats a cinnamon bun" -> "";
    i) face "short grey hair and a thick grey beard" -> "short grey hair";
    j) face "long dark hair and green eyes" -> "long dark hair";
    k) face "shaved sides with a long top" -> "shaved sides with a long top" (no part names another feature);
    l) face "salt-and-pepper crop" -> itself; m) appearance "wears a hair ribbon" -> "";
    o) appearance "wears a crop top, a cropped jacket, veins at his temples" -> "" (crop/cropped/temples count only
       in face_appearance); p) face "balding" -> "balding".
    n) hair_text of the field: "bald on top with grey hair at the sides" and "shaved head with a topknot" are hair
       (a hair word besides the bald words), "none" and "bald" are "" (bald).
[13] Migration (npc_hair.migrate_npc_hair) on stored NPCs: "Npc M" without the field and face "pale skin, auburn
    pixie cut" -> field "auburn pixie cut" (with "Npc W" below: filled 2, hairstyles_removed 2); "Npc H" (field set) untouched; a hairstyle item owned by
    "Npc M" (inventory, garment kind hair) and its equipped_mesh_pieces entry are removed;
    a second run changes nothing ({"filled": 0, "hairstyles_removed": 0}).
    The migration queues NO job (Fable re-check BLOCKER: it runs at import, before any queue handler exists) —
    npc_assets.submit_assets_job is never called during it; a later ordinary save that changes "Npc H"'s field
    calls it once (place=False).
    "Npc W" (face "cropped silver hair") WEARING a body hairstyle "close-cropped grey hair" from a392d74f6: the field
    takes the hairstyle's text "close-cropped grey hair" (its plain body was built with that head), the item goes.
[14] An empty field read off the profile picture (npc_hair.fill_from_pictures, user ruling 2026-12-08), with
    llm_call replaced by a stub that records (task, image_path) and answers per NPC (all LIVING; pooled NPCs are never
    asked — the job reads list_temporary_npcs only, and "Npc O", only in list_pooled_characters, gets no call):
    "Npc P" (field "", picture p.png) answers "**Hair:** Short Auburn Hair, Close-Cropped." -> the cleaner drops the
      markdown, the label and the full stop, the text is lowercased: "short auburn hair, close-cropped"; the save
      queues ONE job for it (place=False, a living NPC re-finished like after a Hair edit); the marker is gone.
    "Npc B" answers "Bald" -> "bald" (a bald head: the field is set, hair_text is "").
    "Npc R" answers "I'm sorry, I can't see an image." -> a refusal: the field stays "", the marker counts
      attempts 1 for its picture id (name:size:mtime_ns); two more runs -> attempts 3; a fourth run asks nothing.
    "Npc S" answers "a red scarf" -> no hair word: a failed try (attempts 1), field "".
    "Npc D" answers "short brown hair and a thick beard, under a red hat" -> only the head-hair clause is kept:
      "short brown hair" (the beard part and the hat clause are cut, extract_hair's rule).
    "Npc K" answers "Hidden" -> a failed try (attempts 1), field "" (never "bald").
    Run 1 asks P, B, R, S, D, K (6 calls) and fills 3 (P, B, D).
    An outage (the stub raises RuntimeError "No LLM available") on a later run: no marker written, the run stops
      after the first call (1 call), Npc S's attempts stay at what they were.
    Media generation off (media_generation_enabled -> False): fill_from_pictures returns 0, asks nobody.
    An NPC awaiting assets (npc_assets.is_awaiting_assets True) is skipped.
    "Npc Q" (field "", no picture) and "Npc F" (field "long red hair") are never asked.
    A new picture for "Npc R" (another size) after it gave up is a new try: one call.
[15] By hand (npc_hair.fill_one_from_picture, the Base body tab's button): "Npc K" (3 tries spent? no — 1) answers
    "short red hair" -> saved, marker gone, one re-finishing job; "Npc Q" (no picture) and "Npc H" (no picture)
    -> ValueError.
"""
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TMP = tempfile.mkdtemp(prefix="smoke_npc_ftf_")
os.environ["STORAGE_DIR"] = TMP
os.environ["INSTANCE_DIR"] = os.path.join(TMP, "instance")
os.environ["ANIMATION_CLIPS_DIR"] = os.path.join(TMP, "clips")
from app.core import paths  # noqa: E402
paths.init(TMP)
from app.core import db  # noqa: E402
db.init_schema()

from app.core import artefact_graph, base_body, figure, garment_hair, model_refs  # noqa: E402

FAILS = []
BSIG, BSIG_B = "base0123abcd", "base89abcdef"
TEXT = "a grey wool coat over a linen shirt, dark trousers and leather boots"


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}" + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


base_body.base_signature = lambda name, profile=None, **_k: BSIG_B if name == "Npc B" else BSIG
base_body.dressed_views = lambda: ("front", "back")
base_body.side_views_dressed = lambda: False


def npc(worn=True, text=TEXT):
    return {"template": "npc-temporary", "outfit_description": text, "outfit_worn": worn,
            "equipped_pieces": {}, "equipped_items": []}


def h8(data):
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:8]


print("[1] the pipeline gate")
check("temp NPC on the pipeline", base_body.is_base_pipeline("Npc A", profile=npc()), True)
_orig_humanoid = model_refs.is_humanoid
model_refs.is_humanoid = lambda *_a, **_k: False
check("non-humanoid off the pipeline", base_body.is_base_pipeline("Npc A", profile=npc()), False)
model_refs.is_humanoid = _orig_humanoid

print("[2] dressed: one meshed shape from the outfit text")
p = npc()
sets = figure.worn_sets("Npc A", pieces={}, profile=p)
check("free_text", sets.free_text, True)
inputs = figure.shape_inputs("Npc A", sets, bsig=BSIG, variant="rigged", profile=p)
want_inputs = {"free_text": True, "views": "dressed_reference", "version": figure.SHAPE_VERSION, "base_signature": BSIG,
               "base_variant": "rigged", "hair_in_body": False, "side_views": False,
               "dress_text": {"front": "they now wear " + TEXT, "back": "they now wear " + TEXT}}
check("shape_inputs", inputs, want_inputs)
key = figure.shape_key("Npc A", sets, bsig=BSIG, variant="rigged", profile=p)
check("shape key", key, "ob" + h8(want_inputs))
check("is_plain", figure.is_plain(key), False)
wanted = figure.wanted_figure("Npc A", profile=p)
check("wanted shape", wanted.shape, key)
check("wanted free_text", wanted.free_text, True)
check("as_dict free_text", wanted.as_dict().get("free_text"), True)
check("from_dict round trip", figure.Figure.from_dict(wanted.as_dict()).free_text, True)

print("[3] undressed: the plain body")
for worn in (False, "false"):
    p = npc(worn)
    s = figure.worn_sets("Npc A", pieces={}, profile=p)
    check(f"free_text ({worn!r})", s.free_text, False)
    check(f"shape key ({worn!r})", figure.shape_key("Npc A", s, bsig=BSIG, variant="rigged", profile=p), BSIG)
    check(f"as_dict has no free_text ({worn!r})", "free_text" in figure.wanted_figure("Npc A", profile=p).as_dict(),
          False)
p = npc(True, "  ")
check("empty text -> plain", figure.wanted_figure("Npc A", profile=p).shape, BSIG)

print("[4] the key follows text and base")
p2 = npc(True, "a red summer dress")
check("other text, other key", figure.wanted_figure("Npc A", profile=p2).shape != key, True)
check("other base, other key", figure.wanted_figure("Npc B", profile=npc()).shape != key, True)

print("[5] a character without a free-text wardrobe carries views, never free_text")
full = {"template": "roleplay", "outfit_description": TEXT, "equipped_pieces": {}, "equipped_items": []}
s = figure.worn_sets("Demo", pieces={}, profile=full)
check("full template: free_text", s.free_text, False)
check("full template: plain", figure.shape_key("Demo", s, bsig=BSIG, variant="rigged", profile=full), BSIG)
full_inputs = figure.shape_inputs("Demo", s, bsig=BSIG, variant="rigged", profile=full)
check("full template: views input", full_inputs.get("views"), "dressed_reference")
check("full template: no free_text input", "free_text" in full_inputs, False)

hd = {"template": "human-default", "outfit_description": TEXT, "outfit_worn": True, "equipped_pieces": {},
      "equipped_items": []}
s = figure.worn_sets("Demo", pieces={}, profile=hd)
check("human-default dressed: free_text", s.free_text, False)
check("human-default dressed: plain", figure.shape_key("Demo", s, bsig=BSIG, variant="rigged", profile=hd), BSIG)
check("human-default leftovers still sign",
      model_refs.outfit_signature_raw({"top": "x"}, [], "Demo", profile=hd) != "wearing: " + TEXT, True)

print("[6] delivered: plain until the shape is built")
_orig_stored = figure._shape_stored
figure._shape_stored = lambda *_a, **_k: False
p = npc()
w, d = figure._delivered("Npc A", profile=p)
check("delivered shape (not built)", d.shape, BSIG)
check("delivered free_text (not built)", d.free_text, False)
check("left_out outfit text", d.left_out.get(figure.FREE_TEXT_KEY), figure.LEFT_OFF_SHAPE)
rows = [r for r in figure._pending("Npc A", w, d, p) if r["key"] == figure.FREE_TEXT_KEY]
check("one pending row", [(r["wanted"], r["delivered"]) for r in rows], [("in_body", "left_out")])
figure._shape_stored = lambda *_a, **_k: True
w, d = figure._delivered("Npc A", profile=p)
check("delivered shape (built)", d.shape, w.shape)
check("delivered free_text (built)", d.free_text, True)
check("no pending row when built",
      [r for r in figure._pending("Npc A", w, d, p) if r["key"] == figure.FREE_TEXT_KEY], [])
figure._shape_stored = _orig_stored

print("[7] a temporary NPC mints no hairstyle")
calls = []
import app.models.character as character_mod  # noqa: E402
profiles = {"Npc A": dict(npc(), character_appearance="short dark hair"),
            "Demo": dict(full, character_appearance="short dark hair")}
_orig = (character_mod.get_character_profile, garment_hair.worn_hair_id, garment_hair.hairstyles,
         garment_hair.appearance_hair_text, garment_hair.create_hairstyle, garment_hair.default_mode)
character_mod.get_character_profile = lambda name: dict(profiles[name])
garment_hair.worn_hair_id = lambda *_a, **_k: ""
garment_hair.hairstyles = lambda *_a, **_k: []
garment_hair.appearance_hair_text = lambda *_a, **_k: "short dark hair"
garment_hair.default_mode = lambda: garment_hair.HAIRDECK_MODE
garment_hair.create_hairstyle = lambda name, desc, mode="": calls.append((name, mode)) or "hair_x"
check("the NPC: nothing", garment_hair.ensure_hairstyle("Npc A"), "")
garment_hair.ensure_hairstyle("Demo")
check("modes", calls, [("Demo", "")])
(character_mod.get_character_profile, garment_hair.worn_hair_id, garment_hair.hairstyles,
 garment_hair.appearance_hair_text, garment_hair.create_hairstyle, garment_hair.default_mode) = _orig

print("[8] the GC keeps the dressed figure of an undressed NPC")
undressed = npc(False)
dressed_sig = model_refs.free_text_dressed_signature("Npc A", undressed)
raw = (model_refs.outfit_signature_raw({}, [], "Npc A", profile=npc(True))
       + model_refs.mesh_variant("Npc A", {}, npc(True)))
check("dressed signature by hand", dressed_sig, hashlib.md5(raw.encode()).hexdigest()[:12])
check("starts from the dressed text", model_refs.outfit_signature_raw({}, [], "Npc A", profile=npc(True)),
      "wearing: " + TEXT)
undressed_raw = (model_refs.outfit_signature_raw({}, [], "Npc A", profile=undressed)
                 + model_refs.mesh_variant("Npc A", {}, undressed))
check("differs from the undressed one", dressed_sig != hashlib.md5(undressed_raw.encode()).hexdigest()[:12], True)
check("no dressed signature for a full template", model_refs.free_text_dressed_signature("Demo", full), "")
character_mod.get_character_profile = lambda name: dict(undressed)
base_body.front_texture_signature = lambda *_a, **_k: ""
roots = artefact_graph.Roots(worn="0" * 12, base=BSIG, free_text_dressed=dressed_sig)
_out, shapes, unsure = artefact_graph._current_textures("Npc A", {dressed_sig}, roots, {})
check("dressed shape kept", key in shapes, True)
check("nothing unsure", unsure, set())
character_mod.get_character_profile = _orig[0]

print("[9] structured leftovers neither sign nor build")
ghost = dict(npc(), equipped_pieces={"top": "ghost_item"}, equipped_items=["x"])
s = figure.worn_sets("Npc A", profile=ghost)
check("free_text with a leftover piece", (s.free_text, s.pieces), (True, {}))
check("same key as without it", figure.shape_key("Npc A", s, bsig=BSIG, variant="rigged", profile=ghost), key)
check("leftovers do not sign (dressed)",
      model_refs.outfit_signature_raw({"top": "ghost_item"}, ["x"], "Npc A", profile=ghost), "wearing: " + TEXT)
check("…and undressed differs",
      model_refs.outfit_signature_raw({"top": "ghost_item"}, ["x"], "Npc A",
                                      profile=dict(ghost, outfit_worn=False)) != "wearing: " + TEXT, True)
_orig_mode = garment_hair.hair_mode
garment_hair.hair_mode = lambda *_a, **_k: garment_hair.BODY_MODE
s = figure.worn_sets("Npc A", pieces={}, profile=npc())
check("a body hairstyle: hair_in_body", s.hair_in_body, True)
check("…another key", figure.shape_key("Npc A", s, bsig=BSIG, variant="rigged", profile=npc()) != key, True)
garment_hair.hair_mode = _orig_mode

print("[10] the stored NPC: one signature per state")
from app.models.character import save_character_profile  # noqa: E402
save_character_profile("Npc S", dict(ghost, character_name="Npc S"), create_new=True)
dressed_now = model_refs.current_outfit_state("Npc S")[2]
save_character_profile("Npc S", dict(ghost, character_name="Npc S", outfit_worn=False))
undressed_now = model_refs.current_outfit_state("Npc S")[2]
check("dressed == free_text_dressed_signature",
      dressed_now, model_refs.free_text_dressed_signature("Npc S", dict(ghost, outfit_worn=False)))
check("undressed is another signature", undressed_now != dressed_now, True)

print("[11] the NPC's hair is its field")
from app.core import npc_hair  # noqa: E402
from app.models import inventory  # noqa: E402
from app.models.character import get_character_profile  # noqa: E402


def stored_npc(name, hair=None, **extra):
    data = dict(npc(), character_name=name, **extra)
    if hair is not None:
        data[npc_hair.HAIR_FIELD] = hair
    save_character_profile(name, data, create_new=True)


stored_npc("Npc H", "close-cropped grey hair", equipped_mesh_pieces={"hair": "x"})
check("no hairstyle", (garment_hair.ensure_hairstyle("Npc H"), garment_hair.hairstyles("Npc H")), ("", []))
try:
    garment_hair.create_hairstyle("Npc H", "short red hair", "body")
    check("create_hairstyle refuses", "no error", "ValueError")
except ValueError as e:
    check("create_hairstyle refuses", type(e).__name__, "ValueError")
check("in the body", (garment_hair.hair_mode("Npc H"), garment_hair.hair_in_body("Npc H")), ("body", True))
check("the text everywhere", (garment_hair.body_hair_text("Npc H"), base_body.hair_text("Npc H"),
                              base_body.base_head("Npc H")), ("close-cropped grey hair",) * 3)
check("short hair stays off the back", garment_hair.hair_behind_shoulders("Npc H"), False)
ph = get_character_profile("Npc H")
check("picture front keeps the picture's hair", base_body.BALD_HEAD in " ".join(base_body.picture_head("Npc H",
      base_body.hair_text("Npc H"), ph)), False)
back = base_body.base_prompt("Npc H", "back", profile=ph)[0]
check("back view names the hair, not bald", ("close-cropped grey hair" in back, "bald" in back), (True, False))
check("no worn hairstyle id", garment_hair.worn_hair_id("Npc H"), "")
check("its one head (GC roots)", garment_hair.owned_heads("Npc H"), {"close-cropped grey hair"})
from app.core import npc_assets  # noqa: E402
check("a Hair edit is a figure edit", npc_assets.figure_inputs(ph) != npc_assets.figure_inputs(
    dict(ph, **{npc_hair.HAIR_FIELD: "long red hair"})), True)
stored_npc("Npc L", "long braided black hair")
check("long hair falls behind", garment_hair.hair_behind_shoulders("Npc L"), True)
stored_npc("Npc K", "bald")
stored_npc("Npc E", "")
check("bald and empty", [(garment_hair.hair_mode(n), base_body.base_head(n)) for n in ("Npc K", "Npc E")],
      [("", ""), ("", "")])
save_character_profile("Plain C", {"template": "base-character", "character_name": "Plain C",
                                   "character_appearance": "short red hair"}, create_new=True)
try:
    garment_hair.create_hairstyle("Plain C", "short red hair", "body")
    check("a non-NPC without a slot raises", "no error", "ValueError")
except ValueError as e:
    check("a non-NPC without a slot raises", type(e).__name__, "ValueError")

print("[12] extraction")
X = npc_hair.extract_hair
check("a", X({"face_appearance": "{gender}, {age} years old, square jaw, short grey hair, brown eyes",
              "character_appearance": "heavy-set, short grey hair"}), "short grey hair")
check("b", X({"face_appearance": "oval face, sleek black bob, green eyes"}), "sleek black bob")
check("c", X({"character_appearance": "full red beard, bushy eyebrows"}), "")
check("d", X({"face_appearance": "shaved head, grey stubble"}), "bald")
check("e", X({"face_appearance": "long blonde braids", "character_appearance": "freckles, a high ponytail"}),
      "long blonde braids, a high ponytail")
check("f", X({"character_appearance": "always locks the door behind her, short black hair"}), "short black hair")
check("g", X({"character_appearance": "a shawl with a long fringe"}), "")
check("h", X({"character_appearance": "eats a cinnamon bun"}), "")
check("i", X({"face_appearance": "short grey hair and a thick grey beard"}), "short grey hair")
check("j", X({"face_appearance": "long dark hair and green eyes"}), "long dark hair")
check("k", X({"face_appearance": "shaved sides with a long top"}), "shaved sides with a long top")
check("l", X({"face_appearance": "salt-and-pepper crop"}), "salt-and-pepper crop")
check("m", X({"character_appearance": "wears a hair ribbon"}), "")
check("o", X({"character_appearance": "wears a crop top, a cropped jacket, veins at his temples"}), "")
check("p", X({"face_appearance": "balding"}), "balding")
check("n", [npc_hair.hair_text({npc_hair.HAIR_FIELD: v}) for v in (
    "bald on top with grey hair at the sides", "shaved head with a topknot", "none", "bald")],
      ["bald on top with grey hair at the sides", "shaved head with a topknot", "", ""])

print("[13] migration")
import app.models.character as _cm  # noqa: E402
_orig_lists = (_cm.list_temporary_npcs, _cm.list_pooled_characters)
_cm.list_temporary_npcs = lambda: ["Npc M", "Npc H", "Npc W"]
_cm.list_pooled_characters = lambda: []
stored_npc("Npc M", face_appearance="pale skin, auburn pixie cut")
inventory.add_item(name="Old hair", category="garment", owner="Npc M", item_id="hair_npc_m",
                   garment={"kind": "hair", "slot": "hair", "body_slot": "", "mesh_mode": "body",
                            "description": "auburn pixie cut"}, transferable=False, portable=False)
p = get_character_profile("Npc M")
p["equipped_mesh_pieces"] = {"hair": "hair_npc_m"}
save_character_profile("Npc M", p)
stored_npc("Npc W", face_appearance="cropped silver hair")
inventory.add_item(name="W hair", category="garment", owner="Npc W", item_id="hair_npc_w",
                   garment={"kind": "hair", "slot": "hair", "body_slot": "", "mesh_mode": "body",
                            "description": "close-cropped grey hair"}, transferable=False, portable=False)
p = get_character_profile("Npc W")
p["equipped_mesh_pieces"] = {"hair": "hair_npc_w"}
save_character_profile("Npc W", p)
SUBMITS = []
_real_submit = npc_assets.submit_assets_job
npc_assets.submit_assets_job = lambda name, *a, **k: SUBMITS.append((name, k.get("place"))) or "t1"
first = npc_hair.migrate_npc_hair()
check("the migration queues nothing", SUBMITS, [])
pm = get_character_profile("Npc M")
check("first run", first, {"filled": 2, "hairstyles_removed": 2})
check("the worn hairstyle's text", (get_character_profile("Npc W").get(npc_hair.HAIR_FIELD),
                                    inventory.get_item("hair_npc_w")), ("close-cropped grey hair", None))
check("field and nothing worn", (pm.get(npc_hair.HAIR_FIELD), (pm.get("equipped_mesh_pieces") or {}).get("hair"),
                                 inventory.get_item("hair_npc_m")), ("auburn pixie cut", None, None))
check("Npc H untouched", get_character_profile("Npc H").get(npc_hair.HAIR_FIELD), "close-cropped grey hair")
check("second run", npc_hair.migrate_npc_hair(), {"filled": 0, "hairstyles_removed": 0})
p = get_character_profile("Npc H")
p[npc_hair.HAIR_FIELD] = "long red hair"
save_character_profile("Npc H", p)
check("a Hair edit queues one job", SUBMITS, [("Npc H", False)])
npc_assets.submit_assets_job = _real_submit
_cm.list_temporary_npcs, _cm.list_pooled_characters = _orig_lists

print("[14] hair from the profile picture")
import types  # noqa: E402
import app.core.llm_router as _router  # noqa: E402
from app.models.character import get_character_images_dir  # noqa: E402


def pictured_npc(name, hair, picture=None, size=10):
    stored_npc(name, hair)
    if picture:
        d = get_character_images_dir(name)
        d.mkdir(parents=True, exist_ok=True)
        (d / picture).write_bytes(b"x" * size)
        p = get_character_profile(name)
        p["profile_image"] = picture
        save_character_profile(name, p)


pictured_npc("Npc P", "", "p.png")
pictured_npc("Npc B", "", "b.png")
pictured_npc("Npc R", "", "r.png", size=7)
pictured_npc("Npc S", "", "s.png")
pictured_npc("Npc Q", "")
pictured_npc("Npc F", "long red hair", "f.png")
pictured_npc("Npc D", "", "d.png")
pictured_npc("Npc K", "", "k.png")
pictured_npc("Npc O", "", "o.png")
ANSWERS = {"Npc P": "**Hair:** Short Auburn Hair, Close-Cropped.", "Npc B": "Bald",
           "Npc R": "I'm sorry, I can't see an image.", "Npc S": "a red scarf",
           "Npc D": "short brown hair and a thick beard, under a red hat", "Npc K": "Hidden",
           "Npc O": "long hair"}
CALLS = []


def _stub_llm_call(**kw):
    CALLS.append((kw["agent_name"], kw["task"], Path(kw["image_path"]).name))
    if ANSWERS.get("outage"):
        raise RuntimeError("No LLM available for task profile_hair_text")
    return types.SimpleNamespace(content=ANSWERS[kw["agent_name"]])


_real_llm_call = _router.llm_call
_router.llm_call = _stub_llm_call
_cm.list_temporary_npcs = lambda: ["Npc P", "Npc B", "Npc R", "Npc S", "Npc Q", "Npc F", "Npc D", "Npc K"]
_cm.list_pooled_characters = lambda: ["Npc O"]
SUBMITS.clear()
npc_assets.submit_assets_job = lambda name, *a, **k: SUBMITS.append((name, k.get("place"))) or "t1"
check("run 1 fills 3", npc_hair.fill_from_pictures(), 3)
check("run 1 asks P, B, R, S, D, K", sorted(c[0] for c in CALLS),
      ["Npc B", "Npc D", "Npc K", "Npc P", "Npc R", "Npc S"])
check("task and picture", sorted(CALLS)[0], ("Npc B", "profile_hair_text", "b.png"))
check("D: only the head hair", get_character_profile("Npc D").get(npc_hair.HAIR_FIELD), "short brown hair")
check("K: hidden is a failed try", (get_character_profile("Npc K").get(npc_hair.HAIR_FIELD),
                                    get_character_profile("Npc K").get(npc_hair.PICTURE_TRIED_KEY, {}).get("attempts")),
      ("", 1))
check("O (pooled) untouched", get_character_profile("Npc O").get(npc_hair.HAIR_FIELD), "")
pp_ = get_character_profile("Npc P")
check("P's field, no marker", (pp_.get(npc_hair.HAIR_FIELD), npc_hair.PICTURE_TRIED_KEY in pp_),
      ("short auburn hair, close-cropped", False))
check("P and D re-finished once each", sorted(SUBMITS), [("Npc D", False), ("Npc P", False)])
check("B bald", (get_character_profile("Npc B").get(npc_hair.HAIR_FIELD),
                 npc_hair.hair_text(get_character_profile("Npc B"))), ("bald", ""))
check("S no hair word", (get_character_profile("Npc S").get(npc_hair.HAIR_FIELD),
                         get_character_profile("Npc S").get(npc_hair.PICTURE_TRIED_KEY, {}).get("attempts")), ("", 1))
CALLS.clear()
ANSWERS["outage"] = True
npc_hair.fill_from_pictures()
check("an outage: one call, then the run stops, no try spent", (len(CALLS),
      get_character_profile("Npc K").get(npc_hair.PICTURE_TRIED_KEY, {}).get("attempts"),
      get_character_profile("Npc R").get(npc_hair.PICTURE_TRIED_KEY, {}).get("attempts"),
      get_character_profile("Npc S").get(npc_hair.PICTURE_TRIED_KEY, {}).get("attempts")), (1, 1, 1, 1))
ANSWERS.pop("outage")
CALLS.clear()
import app.imagegen.base as _ib  # noqa: E402
_real_media = _ib.media_generation_enabled
_ib.media_generation_enabled = lambda: False
check("media off: nothing", (npc_hair.fill_from_pictures(), CALLS), (0, []))
_ib.media_generation_enabled = _real_media
_real_awaiting = npc_assets.is_awaiting_assets
npc_assets.is_awaiting_assets = lambda name: True
check("awaiting assets: skipped", (npc_hair.fill_from_pictures(), CALLS), (0, []))
npc_assets.is_awaiting_assets = _real_awaiting
check("Q and F untouched", (get_character_profile("Npc Q").get(npc_hair.HAIR_FIELD),
                            get_character_profile("Npc F").get(npc_hair.HAIR_FIELD)), ("", "long red hair"))
ANSWERS["Npc S"] = "I'm sorry"
npc_hair.fill_from_pictures()
npc_hair.fill_from_pictures()
check("R after 3 runs", get_character_profile("Npc R").get(npc_hair.PICTURE_TRIED_KEY, {}).get("attempts"), 3)
CALLS.clear()
npc_hair.fill_from_pictures()
check("a 4th run asks nobody", CALLS, [])
(get_character_images_dir("Npc R") / "r.png").write_bytes(b"x" * 9)
ANSWERS["Npc R"] = "long black hair in a braid"
npc_hair.fill_from_pictures()
check("a new picture is a new try", (CALLS, get_character_profile("Npc R").get(npc_hair.HAIR_FIELD)),
      ([("Npc R", "profile_hair_text", "r.png")], "long black hair in a braid"))
print("[15] by hand: fill_one_from_picture")
ANSWERS["Npc K"] = "short red hair"
SUBMITS.clear()
check("K filled by hand, marker gone", (npc_hair.fill_one_from_picture("Npc K"),
      npc_hair.PICTURE_TRIED_KEY in get_character_profile("Npc K")), ("short red hair", False))
check("K re-finished", SUBMITS, [("Npc K", False)])
for who, exc in (("Npc Q", ValueError), ("Npc H", None)):
    try:
        npc_hair.fill_one_from_picture(who)
        check(f"{who} refused", "no error", exc.__name__ if exc else "no picture")
    except ValueError as e:
        check(f"{who} refused", type(e).__name__, "ValueError")
_router.llm_call = _real_llm_call
npc_assets.submit_assets_job = _real_submit
_cm.list_temporary_npcs, _cm.list_pooled_characters = _orig_lists

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} — {', '.join(FAILS)}")
    sys.exit(1)
print("ALL OK")
