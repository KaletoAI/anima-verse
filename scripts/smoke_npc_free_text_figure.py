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
      {"free_text": True, "version": figure.SHAPE_VERSION, "base_signature": BSIG,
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
[5] Byte-compat: a character with a full template (no free-text wardrobe)
    and NO pieces: free_text False, shape_key == BSIG, shape_inputs has no
    "free_text" key — as before this change. The same for a DRESSED human-default
    character: that template has no outfit system either (a free-text wardrobe),
    but it is no temporary NPC — free_text False, plain; and its structured
    leftovers still sign (outfit_signature_raw of {"top": "x"} is not the text).
[6] Delivered before the shape is built (_shape_stored False): delivered
    shape == BSIG, delivered.free_text False, left_out[FREE_TEXT_KEY] ==
    LEFT_OFF_SHAPE; pending_changes holds ONE row with key FREE_TEXT_KEY,
    wanted "in_body", delivered "left_out". With the shape stored
    (_shape_stored True): delivered shape == wanted shape, free_text True,
    no FREE_TEXT_KEY row.
[7] Hair: ensure_hairstyle for the NPC calls create_hairstyle with mode
    garment_hair.BODY_MODE ("body") although the world default mode is
    "hairdeck"; for a full-template character with mode "" (the world default).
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
want_inputs = {"free_text": True, "version": figure.SHAPE_VERSION, "base_signature": BSIG,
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

print("[5] byte-compat for a character without a free-text wardrobe")
full = {"template": "roleplay", "outfit_description": TEXT, "equipped_pieces": {}, "equipped_items": []}
s = figure.worn_sets("Demo", pieces={}, profile=full)
check("full template: free_text", s.free_text, False)
check("full template: plain", figure.shape_key("Demo", s, bsig=BSIG, variant="rigged", profile=full), BSIG)
check("full template: no free_text input", "free_text" in figure.shape_inputs("Demo", s, bsig=BSIG,
                                                                              variant="rigged", profile=full), False)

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

print("[7] the first hairstyle of a free-text wardrobe is in the body")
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
garment_hair.ensure_hairstyle("Npc A")
garment_hair.ensure_hairstyle("Demo")
check("modes", calls, [("Npc A", garment_hair.BODY_MODE), ("Demo", "")])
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

print("[11] hair without a species slot")
from app.models.character import get_character_profile  # noqa: E402


def stored_npc(name, appearance):
    save_character_profile(name, dict(npc(), character_name=name, character_appearance=appearance), create_new=True)


stored_npc("Npc H", "heavy-set, close-cropped grey hair, weathered face")
hid = garment_hair.ensure_hairstyle("Npc H")
item = garment_hair.worn_hairstyle("Npc H") or {}
g = item.get("garment") or {}
check("one hairstyle, worn", (bool(hid), [i["id"] for i in garment_hair.hairstyles("Npc H")], item.get("id")),
      (True, [hid], hid))
check("mode body, no slot, the hair clause", (g.get("mesh_mode"), g.get("body_slot"), g.get("description")),
      ("body", "", "close-cropped grey hair"))
check("plain body hair", (base_body.hair_text("Npc H"), garment_hair.hair_in_body("Npc H")),
      ("close-cropped grey hair", True))
check("short hair stays off the back", garment_hair.hair_behind_shoulders("Npc H"), False)
stored_npc("Npc L", "slim, long braided black hair")
garment_hair.ensure_hairstyle("Npc L")
check("long hair falls behind", garment_hair.hair_behind_shoulders("Npc L"), True)
stored_npc("Npc K", "heavy-set, weathered face")
check("no hair words: bald, nothing minted", (garment_hair.ensure_hairstyle("Npc K"), garment_hair.hairstyles("Npc K")),
      ("", []))
save_character_profile("Plain C", {"template": "base-character", "character_name": "Plain C",
                                   "character_appearance": "short red hair"}, create_new=True)
try:
    garment_hair.create_hairstyle("Plain C", "short red hair", "body")
    check("a non-NPC without a slot raises", "no error", "ValueError")
except ValueError as e:
    check("a non-NPC without a slot raises", type(e).__name__, "ValueError")

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} — {', '.join(FAILS)}")
    sys.exit(1)
print("ALL OK")
