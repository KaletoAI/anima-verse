#!/usr/bin/env python3
"""Smoke check for the improvement types `model_replace`, `fill_missing`,
`image_rerender` (plan-improvements-queue, tasks 3 + 4), `surface_bake`
(spec-surface-height § 5 no. 3) and `mesh_from_tpose`.

Every expectation below is derived BY HAND from the task contract and from the
generator anchors it builds on — nothing here records what a run happened to
produce.

The key of every subject these types work on ends with a 12-hex TOKEN (the
identity of what makes the work due — the types' docstrings; the values are
derived in scripts/smoke_improvement_key_tokens.py). The expectations here name
the SUBJECT: ``candidates`` strips a trailing ``:<12 hex>``; a gallery file key
(``location:<id>:<file>``) has no token and stays as it is.

The world is a throwaway storage dir. The two BLOCKING generators are replaced
by fakes that persist exactly what the real ones persist (a mesh file plus its
sidecar carrying `backend`), so the READERS stay real: `get_model3d_info` and
`props.list_models` are the production functions, and every "is the asset there
/ which backend made it" assertion goes through them.

  1. The parameter contract is the base class's.  Every type is registered
     by importing the package.  `model_replace` declares
     three required fields (subject, source_backend, target_backend), so a
     complete set validates to itself and a set without `target_backend`
     raises ValueError naming that field.  `subject` carries options, so
     "character" passes the membership check.

  2. A candidate is a subject whose CURRENT model was made by
     `source_backend`.  With no model at all there is no candidate.  After
     demo_a's sidecar records backend "hy", scanning for source "hy" yields
     exactly one candidate, key "character:demo_a" (the `<kind>:<ident>`
     format) and label "demo_a"; scanning for source "tr" yields none —
     nothing was made by "tr" yet.

  3. `apply` is the generation, synchronously.  It must call the mesh
     producer with `backend_glob` = the TARGET backend ("tr"), and once that
     producer has persisted its sidecar, `is_done` — which re-reads the
     sidecar through `get_model3d_info` — must be True.

  4. The producer NEVER raises; it answers {"ok": False, "error": …}.  A
     truthful `apply` therefore has to turn that into an exception, or the
     engine would count a failure as a finished step:
     {"ok": False, "error": "no_tpose_input"} → RuntimeError("no_tpose_input").

  5. A subject already being generated elsewhere is BUSY, not broken.  With
     "demo_b" inside `model3d._generating`, `apply` raises `CandidateBusy`
     (the engine leaves the step pending, no attempt counted) and the
     producer is not called at all — call count stays where it was.

  6. `fill_missing` asks the opposite question: subjects WITHOUT the asset.
     demo_a has a mesh (case 3) and the temporary NPC is not a subject at all
     (case 7), so demo_b is the only candidate.  Its `apply` has no backend
     parameter: it names the MESH OCCASION of the candidate kind (image
     routing, plan Task 16 review note "fill_missing nennt den Anlass pro
     Kandidatenart") — for a character the occasion of its rig
     (`mesh_occasion_for_rig(required_rig)`).  demo_b's rig is patched to
     "generic" → occasion "mesh_creature".  The routing is replaced by a
     table ROUTED (occasion → the backend `explain_occasion` resolves):
     mesh_humanoid "hy", mesh_creature "tr", mesh_object and mesh_building
     "px" — so `subjects.default_mesh_backend("mesh_creature")` is "tr".
     With mesh_creature missing from ROUTED (nothing resolves) `apply`
     raises `CandidateBusy("no backend available for mesh_creature right
     now")` — load, the step waits — and the producer is not called.  With
     it back, the producer is called with backend_glob "" (ROUTED: the
     producer renders on the chain and may fall back along it), and the fake
     producer records the backend the chain resolved ("tr") in the sidecar,
     as the real one does.  Afterwards demo_b has a model, so the candidate
     list is empty.  Fails on commit 4893221f (before Task 16b): [6] aborts
     with "default_mesh_backend() takes 0 positional arguments".

  7. `subjects.characters()` is the ROSTER minus the temporary NPCs: demo_a
     and demo_b are in it, the character whose template is `npc-temporary`
     is not (`is_temporary_npc` reads the template feature).

  8. A prop can only be re-meshed from a source image it HAS.  A prop
     without `source.png` is therefore not a `fill_missing prop_model`
     candidate at all; after the file appears it is, and `apply` calls
     `props._generate` with `mesh_only=True` (re-mesh the existing product
     shot, never burn a new image render) and `mesh_backend_glob` "" (routed
     on "mesh_object"); the stored mesh records "px" (ROUTED["mesh_object"]).
     With mesh_object missing from ROUTED `apply` is CandidateBusy naming
     "mesh_object", the producer not called.

  9. Replacing a backend BY ITSELF is not an improvement, it is a treadmill:
     every candidate would already be `is_done`, the engine would apply
     anyway and a standing entry would regenerate the same models forever.
     `validate` refuses source == target, and `find_candidates` drops any
     subject that is already done — the contract says it returns only the
     unfinished ones, whatever an already-stored parameter set says.

 10. `_generate` does NOT take its module's in-flight slot — only the
     `trigger_*` wrappers do — so calling it directly has to hold the slot,
     or a parallel admin run meshes the same subject twice.  Pre-holding the
     prop's own job key (`props._gen_key(pid, None, "")` — the routed run has
     backend "", the very key `props.trigger_generation` uses for a routed
     run) makes `apply` raise `CandidateBusy`
     without calling the producer; after a successful apply the key is gone
     again, so a second apply runs instead of reporting busy.

 11. `building_source_image` resolves in three steps, and all three are
     reachable: (d) a location with no building-view gallery image at all
     answers "" — such a location is not a `fill_missing building_model`
     candidate, because there would be nothing to generate FROM; (a) with two
     `building-front` images and no model it answers the NEWEST of them
     ("new.png", mtime-ordered — the untyped "map.png" never counts);
     (b) once a model exists whose sidecar names an EXISTING gallery
     file, that file wins ("old.png" — a regeneration re-meshes the picture
     the model was made from); (c) a sidecar naming a file that is gone falls
     back to (a) again.

 12. The building handler runs end to end: with a source image and no model
     the location is the only candidate, `apply` calls
     `location_model3d._generate` with ("new.png", "") — routed on
     "mesh_building" —, the stored sidecar then names backend "px"
     (ROUTED["mesh_building"]) — so the location drops out of `fill_missing`
     and becomes a `model_replace` candidate for source "px".  With
     mesh_building missing from ROUTED `apply` is CandidateBusy naming
     "mesh_building", the producer not called.  Its slot is
     claimed for the duration: a pre-claimed job makes `apply` busy without
     calling the producer, and after a successful apply `is_pending` is False.

 13. The expression handler asks the NPC gate's question.  With
     `peek_cached_expression` answering None both characters are candidates;
     with it answering a path, neither is.  `generate_expression_image` does
     not register in the module's in-flight set, so the busy question goes to
     `expression_regen.is_generating` — True makes `apply` raise
     `CandidateBusy` without rendering.

 14. `image_rerender character_images` works on the PROFILE image: a
     character whose profile image's meta names backend "flux" is a candidate
     for source "flux" and for no other source.  A portrait without a stored
     prompt is not a candidate at all — there would be nothing to render it
     from (the same rule as the missing source image in case 8).

 15. Its `apply` re-renders that profile image with `backend_name` = the
     TARGET backend, `create_new=True` (decision E5: the old portrait stays
     in the gallery) and `use_room=False` (a portrait is not a scene).  The
     new file becomes the profile — `get_character_profile_image` says so —
     and the expression cache is cleared, because every cached variant was
     derived from the old portrait.  `is_done` then reads the NEW profile
     image's meta backend and answers True.

 16. `regenerate_image` reports its failures in the return value
     (`(False, "", "")`) instead of raising, so `apply` has to turn that into
     an exception: RuntimeError("profile regenerate failed").

 17. `location_gallery` candidates are single gallery FILES, keyed
     `location:<id>:<file>`: a gallery image whose meta names the source
     backend AND that has a stored prompt is a candidate; the image without a
     prompt is not, and neither is anything under a source backend nothing
     was made by.  A picture that was DELETED is not a candidate either —
     `delete_gallery_image` keeps both the meta and the stored prompt, so only
     the file's existence tells the two apart.

 18. The stored gallery prompt IS the finished prompt: the core saves the fully
     composed one (`save_gallery_prompt(loc_id, image_name, full_prompt)`), so
     handing it back without `settings_applied` would compose it a second time
     and store a prompt that grows with every pass.  `apply` therefore sends
     `settings_applied: True`, and the image's `prompt_type` with it (an
     untyped re-render of a map tile would be flagged as a room background).

 19. A gallery re-render is a NEW file, so "done" cannot be a property of the
     candidate file: after `apply` the new image carries `backend` = the target
     AND `source_file` = the candidate — `apply` hands the source to the core,
     which writes it in its OWN meta write next to the backend (no second write
     a crash could lose) — and `is_done` answers True through that pair,
     so the candidate disappears from the list.  The background flag follows
     the picture: the core flags the new file, the old one is unflagged, or the
     location would keep showing the image that was just superseded.

 20. The core reports a saturated/unavailable backend as `HTTPException(503)`,
     not as a return value.  Letting that through would count an attempt and
     skip the step for good after two of them, so `apply` translates it into
     `CandidateBusy`.

 21. `surface_bake room_model` works on LAID-OUT rooms that have a model: a
     room whose floor plan is missing is placed in no scene, so its diorama's
     lattice would never be read and it is no subject at all — the same rule
     that keeps a prop without its product shot out of `fill_missing`.  The
     candidate is keyed `room:<location>/<room>` and labelled
     "<location> / <room>".

 22. Candidacy is `read_surface is None`, and validity is part of that
     (spec § 4): after `apply` has baked, the room drops out and `is_done`
     answers True; turning the orientation dial afterwards makes the stored
     lattice read as stale — the very same "no surface" — and the room is a
     candidate again.  `apply` waits the landing paths' 300 s for a Blender
     slot and bakes with the sidecar's fix, RE-READ at apply time: a scan and
     the apply that follows it are minutes apart, and what lands on disk has
     to be the fix that was dialled last.

 23. The bake NEVER raises — it answers a reason, and which one decides the
     step's fate.  A defect ("failed": no Blender, an unreadable model, a
     script that gave up) has to become an exception, or the engine would
     close the step as finished and the model would stay without a floor.
     "busy" — every Blender slot taken for the whole wait — is LOAD: as a
     failure it would burn one of the candidate's two attempts, and a subject
     skipped after two is never resurrected, so a model would lose its floor
     for good because the machine was busy twice (spec § 10: no free slot
     leaves the candidate MISSING).  `apply` raises `CandidateBusy` for it,
     which the engine leaves pending without counting an attempt — that
     engine-side contract is case 14 of `smoke_improvements.py`, which drives
     the engine itself; proven here is that the type raises the right type.
     A model whose bakes kept timing out is held by the retry budget
     (`app.blender.retry_budget`, three retryable ends in a row): `apply`
     raises `CandidateBusy` WITHOUT calling the bake.

 24. A bake invalidates the walk gate's cached lattices.  A room knows its
     location and drops only that one; a prop stands in many locations and
     does not know in which, so its cache goes wholesale (`forget_surfaces()`
     with no argument) — the same rule `props.bake_surfaces` follows.

 25. `surface_bake prop_model` works per ACTIVE VARIANT, keyed
     `prop:<id>/<index>` on the STORE index: the prop with one variant is one
     candidate labelled by its plain name, and a second active variant adds a
     second candidate labelled "(variant 1)".

 26. `mesh_from_tpose` offers the backends a CHARACTER mesh can be bound to,
     and it reads them live.  The patched inventory holds "hy" (mixamo), "tr"
     (generic) and "px" (none, a prop backend), so the field's options are
     exactly [hy (mixamo), tr (generic)] — a prop-only backend could never
     bind a character mesh and must not be offered.  The list is a property,
     not a class attribute: adding "zz" to the inventory makes it appear
     without a restart, which is what a config-editable backend list needs.
     Membership is enforced from that same list, so "px" is refused with the
     base class's message.

 27. A candidate is one (character, outfit signature) pair that HAS the T-pose
     render the mesh producer reads and has NO mesh: demo_c gets renders for
     "0123456789ab", its state fork "0123456789ab-s0f0f0f0f" and
     "fedcba987654", plus the extra view "tpose_back_0123456789ab" — which is
     a VIEW of the first signature, not a fourth combination, so it must not
     add a candidate of its own.  Three candidates therefore, keyed
     "<character>:<signature>" and labelled with the eight-hex stub (the state
     fork keeping its own "-s0f0f"), sorted by label:

        demo_c:0123456789ab           "demo_c · 01234567"
        demo_c:0123456789ab-s0f0f0f0f "demo_c · 01234567-s0f0f"
        demo_c:fedcba987654           "demo_c · fedcba98"

     demo_a and demo_b have meshes but no reference renders, so they
     contribute nothing — the render is the INPUT, not a by-product.

 28. `apply` generates exactly that combination: the producer is called with
     `signature` = the candidate's and NOT forced (the model is missing, and
     forcing would re-generate one that a parallel run may just have made),
     on the backend the entry was created with.  Afterwards `is_done` finds
     the mesh of THAT signature — an exact match, never the serving fallback
     to a neighbouring combination — and the pair drops off the list while the
     other two stay.

 29. Every img2mesh target serves every character's unrigged source, including
     both humanoids and creatures. Backend lists contain no rig declaration.
     A target going offline or disappearing must not remove candidates.
 30. model_replace selects characters solely by the stored source backend;
     both character kinds can regenerate with any img2mesh target.
 31. model_replace.validate accepts img2mesh targets for characters, locations
     and props and rejects a target that is not configured as img2mesh.
     The fill_missing route check uses the same character render-target
     override as the producer.

The printed sections follow execution order, so expectations 9 and 10 are
checked inside the sections whose fixtures they belong to.

Additional queue expectations are derived directly from the feature contract:
conditional fields are excluded unless their earlier selector matches; of two
prop variants only the one without a front image is listed, labelled variant 2;
explicit mesh picks reach each producer without routing; offline options remain
selectable; image generation uses the exact indexed variant and clothing override;
two stored face signatures yield two all-scope candidates and one current-scope
candidate, or zero when the worn signature has no stored mesh.

Usage:  ./.venv/bin/python scripts/smoke_improvement_types.py
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

STORAGE = Path(tempfile.mkdtemp(prefix="improvtypes-smoke-"))
# The configured mesh backends below are INSTANCE config: config.save() puts
# them into this throwaway instance file, never into a world.
INSTANCE = Path(tempfile.mkdtemp(prefix="improvtypes-instance-"))
os.environ["INSTANCE_DIR"] = str(INSTANCE)
os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(prefix="improvtypes-clips-")

from app.core import paths  # noqa: E402
paths.init(STORAGE)
paths.init_instance(INSTANCE)
from app.core import config, db  # noqa: E402
config.load(STORAGE / "config.json", paths.get_instance_config_path())
db.init_schema()
# The legacy whole-body path this smoke covers: since Task 11h (Ruling A13) every humanoid is on
# the base-body pipeline and only a non-humanoid takes it; the humanoid fixture keeps it via this stub.
from app.core import base_body as _legacy_bb
_legacy_bb.is_base_pipeline = lambda *_a, **_k: False

from fastapi import HTTPException  # noqa: E402

from app.core import (  # noqa: E402
    expression_regen, location_gallery, location_model3d, model3d, model_refs, model_surface, props)
from app.core.improvements import registry  # noqa: E402
from app.core.improvements.base import CandidateBusy  # noqa: E402
from app.core.improvements.types import subjects  # noqa: E402
from app.core.model_store import write_sidecar  # noqa: E402
from app.core.timeutils import utc_now_iso  # noqa: E402
from app.imagegen import routing  # noqa: E402
from app.imagegen.occasions import mesh_occasion_for_rig  # noqa: E402
from app.models import world  # noqa: E402
from app.models.character import (add_character_image_metadata,  # noqa: E402
                                  add_character_image_prompt,
                                  get_character_dir,
                                  get_character_images_dir,
                                  get_character_profile_image,
                                  save_character_profile,
                                  set_character_profile_image)
from app.skills import image_regenerate  # noqa: E402

import app.core.improvements.types  # noqa: E402,F401  (registers the types)

FAILURES = []
CHECKED = 0


def check(label, actual, expected):
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'OK ' if ok else 'FAIL'} {label}: {actual!r}"
          + ("" if ok else f" — expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def check_raises(label, exc_type, fn, message=None):
    global CHECKED
    CHECKED += 1
    try:
        fn()
    except exc_type as e:
        ok = message is None or str(e) == message
        print(f"  {'OK ' if ok else 'FAIL'} {label}: {exc_type.__name__}({str(e)!r})"
              + ("" if ok else f" — expected message {message!r}"))
        if not ok:
            FAILURES.append(label)
        return
    except Exception as e:  # noqa: BLE001
        print(f"  FAIL {label}: raised {type(e).__name__}({e!r})"
              f" — expected {exc_type.__name__}")
        FAILURES.append(label)
        return
    print(f"  FAIL {label}: nothing raised — expected {exc_type.__name__}")
    FAILURES.append(label)


# ── fixtures ────────────────────────────────────────────────────────────────

def make_character(name, template=""):
    profile = {"name": name, "appearance": "a weathered farmhand"}
    if template:
        profile["template"] = template
    save_character_profile(name, profile, create_new=True)
    return name


def write_mesh_sidecar(name, backend, signature=None):
    """What the real mesh producer leaves behind: the model file plus its
    sidecar (`model3d.get_model3d_info` reads `backend` from there).

    `signature` None = the worn combination, exactly as the producer resolves
    it; a given one is the stored combination the caller asked for."""
    sig = signature or model_refs.current_outfit_state(name)[2]
    d = get_character_dir(name) / "model3d"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{sig}.glb").write_bytes(b"glTF fake")
    (d / f"{sig}.json").write_text(json.dumps({
        "created_at": utc_now_iso(), "source": "generated",
        "backend": backend, "rig": "mixamo"}), encoding="utf-8")


# ── the producer fakes ──────────────────────────────────────────────────────

MESH_CALLS = []
MESH_RESULT = {"value": None}       # None = persist and succeed
PROP_CALLS = []
BUILDING_CALLS = []


# The image routing's answer per mesh occasion (what `explain_occasion`
# resolves). A routed producer run (backend "") records THAT backend, like
# the real producers record `res["backend"]`.
ROUTED = {"mesh_humanoid": "hy", "mesh_creature": "tr",
          "mesh_object": "px", "mesh_building": "px"}
# The rig per character (`model3d.required_rig`); default mixamo. demo_a
# and demo_b are generic (the model_replace cases replace onto "tr", a
# generic backend — a mixamo character would not be its subject, case 30).
RIGS = {"demo_a": "generic", "demo_b": "generic", "demo_d": "generic"}
EXPLAIN_CALLS = []      # (occasion, character) per explain_occasion call


def fake_mesh(character_name, *, force=False, backend_glob="", signature=None,
              **kwargs):
    MESH_CALLS.append({"name": character_name, "force": force,
                       "backend_glob": backend_glob, "signature": signature})
    if MESH_RESULT["value"] is not None:
        return MESH_RESULT["value"]
    routed = ROUTED[mesh_occasion_for_rig(model3d.required_rig(character_name))]
    write_mesh_sidecar(character_name, backend_glob or routed, signature)
    return {"ok": True}


def fake_prop_generate(prop_id, prompt, negative, image_backend_glob,
                       mesh_backend_glob, **kwargs):
    PROP_CALLS.append({"prop_id": prop_id,
                       "mesh_backend_glob": mesh_backend_glob,
                       "mesh_only": bool(kwargs.get("mesh_only"))})
    gallery = props.model_gallery(prop_id)
    path = gallery.new_path()
    path.write_bytes(b"glTF fake")
    props.write_model_sidecar(path, {
        "created_at": utc_now_iso(), "source": "generated", "format": "glb",
        "rig": "none", "tier": props.DEFAULT_TIER,
        "backend": mesh_backend_glob or ROUTED["mesh_object"]})
    gallery.select(path.name, props.DEFAULT_TIER)
    return {"ok": True}


def fake_building_generate(location_id, source_image, backend_glob,
                           room_id="", **kwargs):
    BUILDING_CALLS.append({"location_id": location_id,
                           "source_image": source_image,
                           "backend_glob": backend_glob})
    owner = location_model3d._owner_id(location_id)
    gallery = location_model3d._gallery(owner, room_id)
    path = gallery.new_path()
    path.write_bytes(b"glTF fake")
    write_sidecar(path, {"created_at": utc_now_iso(), "source": "generated",
                         "format": "glb", "rig": "none",
                         "tier": location_model3d.DEFAULT_TIER,
                         "backend": backend_glob or ROUTED["mesh_building"],
                         "source_image": source_image})
    gallery.select(path.name, location_model3d.DEFAULT_TIER)
    return {"ok": True}


REGEN_CALLS = []
REGEN_OK = {"value": True}          # False = the producer reports a failure


def fake_regenerate_image(character_name, output_path, original_prompt,
                          improvement_request="", workflow_name="",
                          backend_name="", **kwargs):
    """What `image_regenerate.regenerate_image` does to the WORLD on a
    `create_new` run: it writes a new file next to the old one and records the
    backend that made it in that file's image meta (`_regen_meta["backend"]`).
    The readers stay real — `get_character_image_metadata` answers from here."""
    REGEN_CALLS.append({"name": character_name,
                        "output_path": Path(output_path).name,
                        "prompt": original_prompt,
                        "backend_name": backend_name,
                        "create_new": bool(kwargs.get("create_new")),
                        "use_room": bool(kwargs.get("use_room"))})
    if not REGEN_OK["value"]:
        return (False, "", "")
    new_name = Path(output_path).stem + "_v1" + Path(output_path).suffix
    new_path = Path(output_path).parent / new_name
    new_path.write_bytes(b"\x89PNG fake")
    add_character_image_metadata(character_name, new_name,
                                 {"backend": backend_name})
    add_character_image_prompt(character_name, new_name, original_prompt)
    return (True, original_prompt, str(new_path))


GALLERY_CALLS = []
GALLERY_BUSY = {"value": False}     # True = the backend reports load (503)
GALLERY_SEQ = {"n": 0}


async def fake_gallery_generate(location_name, data):
    """What `generate_gallery_image_core` does to the WORLD: it writes a NEW
    gallery file, stores that file's prompt and its generation meta (backend,
    backend_type, model, LoRAs), flags an untyped image as a background — and
    reports the new file name under "image".  Failures never come back as a
    return value; the core raises, and load raises an HTTPException(503)."""
    GALLERY_CALLS.append(dict(data))
    if GALLERY_BUSY["value"]:
        raise HTTPException(status_code=503, detail="zimg ist ausgelastet")
    GALLERY_SEQ["n"] += 1
    new_name = f"{2000 + GALLERY_SEQ['n']}.png"
    (world.get_gallery_dir(location_name) / new_name).write_bytes(b"\x89PNG fake")
    world.save_gallery_prompt(location_name, new_name, data["prompt"])
    meta = {"backend": data["backend"], "backend_type": "http", "model": "",
            "loras": []}
    if data.get("source_file"):
        meta["source_file"] = data["source_file"]      # same write, as the core
    world.set_gallery_image_meta(location_name, new_name, meta)
    # Mirror of the core: every building VIEW is mesh art, never a room
    # background (`building-front` … `building-right`).
    from app.core.view_prompts import building_view
    if not building_view(data.get("prompt_type")):
        world.toggle_background_image(location_name, new_name)
    return {"status": "success", "location": location_name,
            "location_id": location_name, "image": new_name, "warnings": []}


def fake_expression_image(name, *, output_stem, **kwargs):
    """Local image-service boundary; real expression publication stays active."""
    from PIL import Image
    image = output_stem.with_suffix(".png")
    Image.new("RGB", (8, 8), (50, 100, 150)).save(image)
    image.with_suffix(".json").write_text(json.dumps({
        "prompt": kwargs["expression_prompt"], "equipped_pieces": kwargs["equipped_pieces"],
        "equipped_items": kwargs["equipped_items"]}))
    return image


model3d.generate_for_current_outfit = fake_mesh
props._generate = fake_prop_generate
location_model3d._generate = fake_building_generate
expression_regen.render_character_image = fake_expression_image
image_regenerate.regenerate_image = fake_regenerate_image
location_gallery.generate_gallery_image_core = fake_gallery_generate
# The backend INVENTORY, not an asset reader: without configured mesh
# backends `list_mesh_backends` answers {"backends": [], "default": ""} and
# every "which backend is the default" expectation would be vacuous.
# Every img2mesh entry is unrigged and can supply any subject.
MESH_INVENTORY = [{"name": n} for n in ("hy", "tr", "px")]
model3d.list_mesh_backends = lambda occasion="", character="": {
    "backends": list(MESH_INVENTORY),
    "default": ""}
real_mesh_backend_options = subjects.mesh_backend_options
subjects.mesh_backend_options = lambda: [
    {"value": b["name"], "label": b["name"]} for b in MESH_INVENTORY]
model3d.required_rig = lambda name: RIGS.get(name, "mixamo")


def fake_explain_occasion(occasion, character="", pool=None):
    EXPLAIN_CALLS.append((occasion, character))
    return {"id": occasion, "resolved": ROUTED.get(occasion)}


routing.explain_occasion = fake_explain_occasion
# The CONFIGURED mesh backends (`image_generation.backends`) — what
# `subjects.is_img2mesh_backend` reads. Every configured img2mesh is a legal
# model_replace target for characters, buildings and props.
_cfg = config.get_all()
_ig = dict(_cfg.get("image_generation") or {})
# These tiny fake meshes verify queue persistence, not Blender processing.
# Keep reader-triggered delivery/LOD workers away from the fake GLB bytes.
_ig["blender_auto_lod"] = False
_ig["blender_meshopt_delivery"] = False
_ig["backends"] = list(_ig.get("backends") or []) + [
    {"name": n, "api_type": "openai_mesh", "category": "img2mesh",
     "api_url": "http://mesh.invalid", "enabled": True}
    for n in ("hy", "tr", "px", "pz")]
_cfg["image_generation"] = _ig
config.save(_cfg)

BAKE_CALLS = []
BAKE_REASON = {"value": "ok"}      # the reason bake_surface_result reports back
FORGET_CALLS = []


def fake_bake_surface_result(model_path, rotation, *, wait_s=0.0,
                             target_m=0.0, measure="xz"):
    """What `model_surface.bake_surface_result` leaves behind on success: the
    lattice file next to the model, naming the format version, the FILE it was
    baked from and the FIX it was baked under — plus the reason "ok".
    `read_surface` stays the real one, so every "is there a surface" answer
    below goes through the production validity check.

    `target_m`/`measure` are the WORLD size the model is placed at and how that
    size is measured: the lattice step is 0,25 world metres and the lattice is
    cast in model units, so the bake has to be told the placement's own scale."""
    BAKE_CALLS.append({"model": Path(model_path).name,
                       "rotation": model_surface._norm_rotation(rotation),
                       "wait_s": wait_s,
                       "target_m": target_m, "measure": measure})
    if BAKE_REASON["value"] != "ok":
        return None, BAKE_REASON["value"]
    surface = {"version": model_surface.SURFACE_VERSION,
               "source": model_surface._source_of(Path(model_path)),
               "rotation": model_surface._norm_rotation(rotation),
               "baked_at": utc_now_iso(), "blender": "fake", "hits": 1,
               "step": model_surface.SURFACE_STEP_M, "origin": [0.0, 0.0],
               "cols": 1, "rows": 1, "values": [0.0],
               "box_min": [0.0, 0.0, 0.0], "box_max": [1.0, 1.0, 1.0],
               "extent_snapped": [1.0, 1.0, 1.0]}
    model_surface.surface_path(Path(model_path)).write_text(
        json.dumps(surface), encoding="utf-8")
    return surface, "ok"


def fake_forget_surfaces(location_id=""):
    FORGET_CALLS.append(location_id)


model_surface.bake_surface_result = fake_bake_surface_result
# The landing paths take the plain wrapper — it stays exactly what production
# makes of the pair, so patching one fake covers both callers.
model_surface.bake_surface = (
    lambda *a, **kw: fake_bake_surface_result(*a, **kw)[0])
model_surface.forget_surfaces = fake_forget_surfaces

MODEL_REPLACE = registry.get("model_replace")
FILL_MISSING = registry.get("fill_missing")
IMAGE_RERENDER = registry.get("image_rerender")
SURFACE_BAKE = registry.get("surface_bake")
MESH_FROM_TPOSE = registry.get("mesh_from_tpose")

A = make_character("demo_a")
B = make_character("demo_b")
TEMP = make_character("demo_temp", template="npc-temporary")


def subject_key(key):
    """The key without its trailing ``:<12 hex>`` token (unchanged without one)."""
    return re.sub(r":[0-9a-f]{12}$", "", key)


def candidates(improvement_type, params):
    return [(subject_key(c.key), c.label)
            for c in improvement_type.find_candidates(improvement_type.validate(params))]


# ── [1] the parameter contract ──────────────────────────────────────────────
print("[1] model_replace parameters")
check("all nineteen types are registered",
      sorted(t.id for t in registry.list_types()),
      ["artefact_cleanup", "base_refresh", "collision_capsules", "extension_rig_rebuild", "face_cleanup_rerun", "face_retexture", "fallback_rerender", "fill_missing",
       "fit_refit", "garment_fill", "hair_fill", "hand_restore", "image_rerender", "item_images", "mesh_from_tpose", "model_replace", "outfit_rebuild",
       "rig_weight_repair", "surface_bake"])
check("a complete set validates to itself",
      MODEL_REPLACE.validate({"subject": "character", "source_backend": "hy",
                              "target_backend": "tr"}),
      {"subject": "character", "source_backend": "hy", "target_backend": "tr"})
check_raises("a missing target backend is refused", ValueError,
             lambda: MODEL_REPLACE.validate({"subject": "character",
                                             "source_backend": "hy"}),
             "missing parameter 'target_backend'")
check_raises("replacing a backend by itself is refused", ValueError,
             lambda: MODEL_REPLACE.validate({"subject": "character",
                                             "source_backend": "hy",
                                             "target_backend": "hy"}),
             "source and target backend must differ")

# ── [2] candidates are keyed on the CURRENT backend ─────────────────────────
print("[2] model_replace candidates")
REPLACE_HY = {"subject": "character", "source_backend": "hy",
              "target_backend": "tr"}
check("without any model nothing is a candidate",
      candidates(MODEL_REPLACE, REPLACE_HY), [])
write_mesh_sidecar(A, "hy")
check("a model made by 'hy' is one candidate, keyed character:<name>",
      candidates(MODEL_REPLACE, REPLACE_HY), [("character:demo_a", "demo_a")])
check("scanning for a backend nothing was made by finds nothing",
      candidates(MODEL_REPLACE, {"subject": "character",
                                 "source_backend": "tr",
                                 "target_backend": "hy"}), [])
check("a STORED equal-backend set yields no work either (is_done filter)",
      [(subject_key(c.key), c.label) for c in MODEL_REPLACE.find_candidates(
          {"subject": "character", "source_backend": "hy",
           "target_backend": "hy"})], [])
# ── [3] apply generates with the TARGET backend ─────────────────────────────
print("[3] model_replace apply")
MESH_CALLS.clear()
CAND_A = MODEL_REPLACE.find_candidates(MODEL_REPLACE.validate(REPLACE_HY))[0]
MODEL_REPLACE.apply(CAND_A, MODEL_REPLACE.validate(REPLACE_HY), "task-1")
check("the producer ran once, forced, with the target backend", MESH_CALLS,
      [{"name": "demo_a", "force": True, "backend_glob": "tr",
        "signature": None}])
check("is_done reads the fresh sidecar back",
      MODEL_REPLACE.is_done(CAND_A, MODEL_REPLACE.validate(REPLACE_HY)), True)
check("and the subject has dropped out of the candidate list",
      candidates(MODEL_REPLACE, REPLACE_HY), [])

# ── [4] a failing producer must raise ───────────────────────────────────────
print("[4] a producer failure is an exception, not a finished step")
MESH_CALLS.clear()
MESH_RESULT["value"] = {"ok": False, "error": "no_tpose_input"}
check_raises("the error string becomes the RuntimeError", RuntimeError,
             lambda: MODEL_REPLACE.apply(CAND_A,
                                         MODEL_REPLACE.validate(REPLACE_HY),
                                         "task-2"),
             "no_tpose_input")
MESH_RESULT["value"] = None

# ── [5] a subject generated elsewhere is busy ───────────────────────────────
print("[5] the double-start guard is a CandidateBusy")
MESH_CALLS.clear()
with model3d._lock:
    model3d._generating.add("demo_b")
BUSY = type(CAND_A)("character:demo_b", "demo_b")
check_raises("apply refuses while another run holds the subject", CandidateBusy,
             lambda: MODEL_REPLACE.apply(BUSY,
                                         MODEL_REPLACE.validate(REPLACE_HY),
                                         "task-3"))
check("the producer was never called", MESH_CALLS, [])
check("subjects.character_model_pending sees the same guard",
      subjects.character_model_pending("demo_b"), True)
with model3d._lock:
    model3d._generating.discard("demo_b")
check("and the guard is released again",
      subjects.character_model_pending("demo_b"), False)

# ── [6] fill_missing over character models ──────────────────────────────────
print("[6] fill_missing character_model")
FILL_CHAR = {"subject": "character_model"}
check("the occasion's resolved backend is what the routing reports",
      subjects.default_mesh_backend("mesh_creature"), "tr")
check("only the character without a mesh is a candidate",
      candidates(FILL_MISSING, FILL_CHAR), [("character:demo_b", "demo_b")])
from unittest.mock import patch  # noqa: E402
from app.core import base_body as _base_body
with patch.object(_base_body, "is_base_pipeline", lambda name, **kw: True):
    check("a character on the base-body pipeline is the figure Build's: no candidate",
          candidates(FILL_MISSING, FILL_CHAR), [])
    check("and an open step of it is done", FILL_MISSING.is_done(
        type("C", (), {"key": "character:demo_b:t"})(), FILL_MISSING.validate(FILL_CHAR)), True)
MESH_CALLS.clear()
CAND_B = FILL_MISSING.find_candidates(FILL_MISSING.validate(FILL_CHAR))[0]
_saved = ROUTED.pop("mesh_creature")
check_raises("nothing resolves for the rig's occasion → the step waits",
             CandidateBusy,
             lambda: FILL_MISSING.apply(CAND_B, FILL_MISSING.validate(FILL_CHAR),
                                        "task-4a"),
             "no backend available for mesh_creature right now")
check("the producer was never called", MESH_CALLS, [])
ROUTED["mesh_creature"] = _saved
EXPLAIN_CALLS.clear()
FILL_MISSING.apply(CAND_B, FILL_MISSING.validate(FILL_CHAR), "task-4")
check("apply generates ROUTED (backend '')", MESH_CALLS,
      [{"name": "demo_b", "force": True, "backend_glob": "",
        "signature": None}])
check("the stored mesh records the backend the chain resolved",
      (subjects.character_model("demo_b") or {}).get("backend"), "tr")
check("is_done is simply 'the asset exists now'",
      FILL_MISSING.is_done(CAND_B, FILL_MISSING.validate(FILL_CHAR)), True)
check("nothing is missing any more", candidates(FILL_MISSING, FILL_CHAR), [])

# ── [7] the roster excludes temporary NPCs ──────────────────────────────────
print("[7] subjects.characters()")
check("demo_a and demo_b are subjects, the temporary NPC is not",
      subjects.characters(), ["demo_a", "demo_b"])

# ── [8] props need a source image before they can be meshed ─────────────────
print("[8] fill_missing prop_model")
FILL_PROP = {"subject": "prop_model"}
PROP = props.create_prop(name="Oak Chair")["id"]
check("a prop without source.png is NOT a candidate",
      candidates(FILL_MISSING, FILL_PROP), [])
check("subjects.prop_has_source agrees", subjects.prop_has_source(PROP), False)
(props.prop_dir(PROP, create=True) / props.SOURCE_NAME).write_bytes(b"\x89PNG fake")
check("with the product shot on disk it becomes a candidate",
      candidates(FILL_MISSING, FILL_PROP), [(f"prop:{PROP}", "Oak Chair")])
PROP_CALLS.clear()
CAND_P = FILL_MISSING.find_candidates(FILL_MISSING.validate(FILL_PROP))[0]
PROP_KEY = props._gen_key(PROP, None, "")
with props._lock:
    props._generating.add(PROP_KEY)
check_raises("a held job key makes apply busy", CandidateBusy,
             lambda: FILL_MISSING.apply(CAND_P,
                                        FILL_MISSING.validate(FILL_PROP),
                                        "task-5"))
check("the producer was never called", PROP_CALLS, [])
with props._lock:
    props._generating.discard(PROP_KEY)
_saved = ROUTED.pop("mesh_object")
check_raises("nothing resolves for mesh_object → the step waits", CandidateBusy,
             lambda: FILL_MISSING.apply(CAND_P, FILL_MISSING.validate(FILL_PROP),
                                        "task-5a"),
             "no backend available for mesh_object right now")
check("the producer was never called", PROP_CALLS, [])
ROUTED["mesh_object"] = _saved
FILL_MISSING.apply(CAND_P, FILL_MISSING.validate(FILL_PROP), "task-6")
check("apply re-meshes the existing image ROUTED (backend '')", PROP_CALLS,
      [{"prop_id": PROP, "mesh_backend_glob": "", "mesh_only": True}])
check("the job slot is released again", props._generating, set())
check("the stored mesh records the backend the chain resolved",
      (subjects.prop_model(PROP) or {}).get("backend"), "px")
check("and the prop is no longer missing a model",
      candidates(FILL_MISSING, FILL_PROP), [])

# ── [9] building_source_image resolves in three steps ───────────────────────
print("[9] subjects.building_source_image")
LOC_ID = world.add_location("Crossroads Inn", "A stone house at the fork.")["id"]
BARE_ID = world.add_location("Empty Field", "Grass, nothing else.")["id"]
GALLERY = world.get_gallery_dir(LOC_ID)
GALLERY.mkdir(parents=True, exist_ok=True)
for _name in ("old.png", "new.png", "map.png"):
    (GALLERY / _name).write_bytes(b"\x89PNG fake")
# Deterministic age instead of write order: old.png is a minute older.
_NOW = (GALLERY / "new.png").stat().st_mtime
os.utime(GALLERY / "old.png", (_NOW - 60, _NOW - 60))
check("(d) no building-view image at all → no source",
      subjects.building_source_image(LOC_ID), "")
world.set_gallery_image_type(LOC_ID, "old.png", "building-front")
world.set_gallery_image_type(LOC_ID, "new.png", "building-front")
check("(a) without a model the NEWEST building-front image wins",
      subjects.building_source_image(LOC_ID), "new.png")
check("(d) a location without any gallery image has none either",
      subjects.building_source_image(BARE_ID), "")
check("and neither location has a building model yet",
      [subjects.building_model(LOC_ID), subjects.building_model(BARE_ID)],
      [None, None])

# ── [10] the building handler, end to end ───────────────────────────────────
print("[10] fill_missing building_model")
FILL_BUILDING = {"subject": "building_model"}
check("only the location with a source image is a candidate",
      candidates(FILL_MISSING, FILL_BUILDING),
      [(f"location:{LOC_ID}", "Crossroads Inn")])
CAND_L = FILL_MISSING.find_candidates(FILL_MISSING.validate(FILL_BUILDING))[0]
check("the job slot can be claimed", location_model3d.claim_job(
    LOC_ID, kind=subjects._BUILDING_JOB_KIND), True)
check_raises("a claimed slot makes apply busy", CandidateBusy,
             lambda: FILL_MISSING.apply(CAND_L,
                                        FILL_MISSING.validate(FILL_BUILDING),
                                        "task-7"))
check("the producer was never called", BUILDING_CALLS, [])
location_model3d.release_job(LOC_ID, kind=subjects._BUILDING_JOB_KIND)
_saved = ROUTED.pop("mesh_building")
check_raises("nothing resolves for mesh_building → the step waits",
             CandidateBusy,
             lambda: FILL_MISSING.apply(CAND_L,
                                        FILL_MISSING.validate(FILL_BUILDING),
                                        "task-7a"),
             "no backend available for mesh_building right now")
check("the producer was never called", BUILDING_CALLS, [])
ROUTED["mesh_building"] = _saved
FILL_MISSING.apply(CAND_L, FILL_MISSING.validate(FILL_BUILDING), "task-8")
check("apply meshes the newest building image ROUTED (backend '')",
      BUILDING_CALLS, [{"location_id": LOC_ID, "source_image": "new.png",
                        "backend_glob": ""}])
check("the slot is released again", location_model3d.is_pending(LOC_ID), False)
check("the stored sidecar names the backend the chain resolved",
      (subjects.building_model(LOC_ID) or {}).get("backend"), "px")
check("nothing is missing any more", candidates(FILL_MISSING, FILL_BUILDING), [])
check("and the location is now a model_replace candidate for 'px'",
      candidates(MODEL_REPLACE, {"subject": "location", "source_backend": "px",
                                 "target_backend": "pz"}),
      [(f"location:{LOC_ID}", "Crossroads Inn")])
MODEL_PATH = location_model3d.find_building_model(LOC_ID)
SIDECAR = json.loads(MODEL_PATH.with_suffix(".json").read_text(encoding="utf-8"))
SIDECAR["source_image"] = "old.png"
MODEL_PATH.with_suffix(".json").write_text(json.dumps(SIDECAR), encoding="utf-8")
check("(b) the active model's own source image wins over the newest",
      subjects.building_source_image(LOC_ID), "old.png")
SIDECAR["source_image"] = "gone.png"
MODEL_PATH.with_suffix(".json").write_text(json.dumps(SIDECAR), encoding="utf-8")
check("(c) a source image that is gone falls back to the newest",
      subjects.building_source_image(LOC_ID), "new.png")

# ── [11] the expression handler ─────────────────────────────────────────────
print("[11] fill_missing character_expressions")
FILL_EXPR = {"subject": "character_expressions"}
check("no cached variant → every character is a candidate",
      candidates(FILL_MISSING, FILL_EXPR),
      [("character:demo_a", "demo_a"), ("character:demo_b", "demo_b")])
CAND_E = FILL_MISSING.find_candidates(FILL_MISSING.validate(FILL_EXPR))[0]
import threading
_expression_entered, _expression_release = threading.Event(), threading.Event()
def blocking_expression(name, **kwargs):
    _expression_entered.set()
    assert _expression_release.wait(10)
    return fake_expression_image(name, **kwargs)
expression_regen.render_character_image = blocking_expression
_attempt = expression_regen.start_expression_attempt(
    expression_regen.expression_snapshot("demo_a"), force=True, ignore_feature_gate=True)
assert _expression_entered.wait(5)
try:
    check_raises("a render already running makes apply busy", CandidateBusy,
        lambda: FILL_MISSING.apply(CAND_E, FILL_MISSING.validate(FILL_EXPR), "task-9"))
finally:
    _expression_release.set()
    with expression_regen.render_lock("demo_a"):
        pass
    expression_regen.render_character_image = fake_expression_image
assert expression_regen.get_cached_expression(expression_regen.expression_snapshot("demo_a")) is not None
FILL_MISSING.apply(
    next(c for c in FILL_MISSING.find_candidates(FILL_MISSING.validate(FILL_EXPR))
         if subject_key(c.key) == "character:demo_b"),
    FILL_MISSING.validate(FILL_EXPR), "task-10")
check("a cached variant → nobody is a candidate",
      candidates(FILL_MISSING, FILL_EXPR), [])
check("and is_done says so", FILL_MISSING.is_done(
    CAND_E, FILL_MISSING.validate(FILL_EXPR)), True)

# ── [12] image_rerender over character portraits ────────────────────────────
print("[12] image_rerender character_images")
RERENDER = {"subject": "character_images", "source_backend": "flux",
            "target_backend": "zimg"}
check_raises("re-rendering into the same backend is refused", ValueError,
             lambda: IMAGE_RERENDER.validate({"subject": "character_images",
                                              "source_backend": "flux",
                                              "target_backend": "flux"}),
             "source and target backend must differ")
PORTRAIT_DIR = get_character_images_dir(A)
PORTRAIT_DIR.mkdir(parents=True, exist_ok=True)
(PORTRAIT_DIR / "portrait.png").write_bytes(b"\x89PNG fake")
add_character_image_metadata(A, "portrait.png", {"backend": "flux"})
set_character_profile_image(A, "portrait.png")
check("a portrait without a stored prompt is NOT a candidate",
      candidates(IMAGE_RERENDER, RERENDER), [])
add_character_image_prompt(A, "portrait.png", "a weathered farmhand, portrait")
check("with a prompt the 'flux' portrait is one candidate",
      candidates(IMAGE_RERENDER, RERENDER), [("character:demo_a", "demo_a")])
check("scanning for a backend nothing was made by finds nothing",
      candidates(IMAGE_RERENDER, {"subject": "character_images",
                                  "source_backend": "sdxl",
                                  "target_backend": "zimg"}), [])
REGEN_CALLS.clear()
CAND_I = IMAGE_RERENDER.find_candidates(IMAGE_RERENDER.validate(RERENDER))[0]
IMAGE_RERENDER.apply(CAND_I, IMAGE_RERENDER.validate(RERENDER), "task-11")
check("the new file is the profile image now",
      get_character_profile_image(A), "portrait_v1.png")
check("and the actual expression cache was dropped",
      expression_regen.get_cached_expression(expression_regen.expression_snapshot(A)), None)
check("is_done reads the new profile image's meta backend",
      IMAGE_RERENDER.is_done(CAND_I, IMAGE_RERENDER.validate(RERENDER)), True)
check("the character has dropped out of the candidate list",
      candidates(IMAGE_RERENDER, RERENDER), [])
REGEN_OK["value"] = False
check_raises("a producer failure becomes an exception", RuntimeError,
             lambda: IMAGE_RERENDER.apply(
                 type(CAND_I)("character:demo_a", "demo_a"),
                 IMAGE_RERENDER.validate({"subject": "character_images",
                                          "source_backend": "zimg",
                                          "target_backend": "flux"}),
                 "task-12"),
             "profile regenerate failed")
REGEN_OK["value"] = True

# ── [13] image_rerender over a location gallery ─────────────────────────────
print("[13] image_rerender location_gallery")
GALLERY_RERENDER = {"subject": "location_gallery", "source_backend": "flux",
                    "target_backend": "zimg"}
world.set_gallery_image_meta(LOC_ID, "old.png", {"backend": "flux"})
world.set_gallery_image_meta(LOC_ID, "new.png", {"backend": "flux"})
world.save_gallery_prompt(LOC_ID, "new.png", "a stone house at the fork")
check("only the image with a stored prompt can be re-rendered",
      [g["filename"] for g in subjects.gallery_images(LOC_ID)], ["new.png"])
check("it is one candidate, keyed location:<id>:<file>",
      candidates(IMAGE_RERENDER, GALLERY_RERENDER),
      [(f"location:{LOC_ID}:new.png", "Crossroads Inn / new.png")])
check("scanning for a backend nothing was made by finds nothing",
      candidates(IMAGE_RERENDER, {"subject": "location_gallery",
                                  "source_backend": "zimg",
                                  "target_backend": "flux"}), [])

# A second location whose image is untyped (so the core flags it as a
# background) — plus a picture that was DELETED while its meta and prompt
# stayed behind, which is what delete_gallery_image leaves.
MILL_ID = world.add_location("Riverside Mill", "A mill by the river.")["id"]
MILL_GALLERY = world.get_gallery_dir(MILL_ID)
MILL_GALLERY.mkdir(parents=True, exist_ok=True)
(MILL_GALLERY / "shot.png").write_bytes(b"\x89PNG fake")
world.set_gallery_image_meta(MILL_ID, "shot.png", {"backend": "flux"})
world.save_gallery_prompt(MILL_ID, "shot.png", "a mill by the river, daylight")
world.toggle_background_image(MILL_ID, "shot.png")
world.set_gallery_image_meta(MILL_ID, "gone.png", {"backend": "flux"})
world.save_gallery_prompt(MILL_ID, "gone.png", "a mill by the river, at night")
check("a deleted picture is no subject, meta and prompt notwithstanding",
      [g["filename"] for g in subjects.gallery_images(MILL_ID)], ["shot.png"])
check("both locations' 'flux' images are candidates",
      candidates(IMAGE_RERENDER, GALLERY_RERENDER),
      [(f"location:{LOC_ID}:new.png", "Crossroads Inn / new.png"),
       (f"location:{MILL_ID}:shot.png", "Riverside Mill / shot.png")])
CAND_G = IMAGE_RERENDER.find_candidates(
    IMAGE_RERENDER.validate(GALLERY_RERENDER))[1]
GALLERY_CALLS.clear()
IMAGE_RERENDER.apply(CAND_G, IMAGE_RERENDER.validate(GALLERY_RERENDER),
                     "task-13")
check("apply renders the STORED (already composed) prompt on the target "
      "backend, with the image's type", GALLERY_CALLS,
      [{"prompt": "a mill by the river, daylight", "settings_applied": True,
        "room_id": "", "prompt_type": "", "backend": "zimg",
        "source_file": "shot.png"}])
check("the new image names its source, next to the core's own meta",
      world.get_gallery_image_metas(MILL_ID).get("2001.png"),
      {"backend": "zimg", "backend_type": "http", "model": "", "loras": [],
       "source_file": "shot.png"})
check("the background flag moved to the new picture",
      world.get_background_images(MILL_ID), ["2001.png"])
check("is_done finds the replacement, not the candidate file",
      IMAGE_RERENDER.is_done(CAND_G, IMAGE_RERENDER.validate(GALLERY_RERENDER)),
      True)
check("so the re-rendered image has dropped out of the candidate list",
      candidates(IMAGE_RERENDER, GALLERY_RERENDER),
      [(f"location:{LOC_ID}:new.png", "Crossroads Inn / new.png")])
GALLERY_CALLS.clear()
GALLERY_BUSY["value"] = True
CAND_G2 = IMAGE_RERENDER.find_candidates(
    IMAGE_RERENDER.validate(GALLERY_RERENDER))[0]
check_raises("a 503 from the core is load, not a defect", CandidateBusy,
             lambda: IMAGE_RERENDER.apply(
                 CAND_G2, IMAGE_RERENDER.validate(GALLERY_RERENDER), "task-14"),
             "zimg ist ausgelastet")
check("and the candidate stayed exactly as it was",
      candidates(IMAGE_RERENDER, GALLERY_RERENDER),
      [(f"location:{LOC_ID}:new.png", "Crossroads Inn / new.png")])
GALLERY_BUSY["value"] = False

# ── [14] surface_bake over room models ──────────────────────────────────────
print("[14] surface_bake room_model")
BAKE_ROOM = {"subject": "room_model"}


def set_room_layout(location_id, room_id, layout):
    """Only the PRESENCE of a floor plan is the gate here, so a minimal one is
    stored directly rather than through the layout sanitizer."""
    data = world._load_world_data()
    for _loc in data.get("locations", []):
        if _loc.get("id") != location_id:
            continue
        for _room in _loc.get("rooms", []):
            if _room.get("id") == room_id:
                _room["layout"] = layout
    world.upsert_locations(data["locations"], sync_world=True)


TAPROOM = world.add_room(LOC_ID, "Taproom", sync_world=True)["id"]
CELLAR = world.add_room(LOC_ID, "Cellar", sync_world=True)["id"]
fake_building_generate(LOC_ID, "new.png", "tr", room_id=TAPROOM)
fake_building_generate(LOC_ID, "new.png", "tr", room_id=CELLAR)
check("both rooms have a model", [
    bool(location_model3d.find_building_model(LOC_ID, TAPROOM)),
    bool(location_model3d.find_building_model(LOC_ID, CELLAR))], [True, True])
set_room_layout(LOC_ID, TAPROOM, {"w": 6.0, "h": 4.0})
check("only the LAID-OUT room is a subject",
      candidates(SURFACE_BAKE, BAKE_ROOM),
      [(f"room:{LOC_ID}/{TAPROOM}", "Crossroads Inn / Taproom")])
BAKE_CALLS.clear()
FORGET_CALLS.clear()
CAND_R = SURFACE_BAKE.find_candidates(SURFACE_BAKE.validate(BAKE_ROOM))[0]
ROOM_MODEL = location_model3d.find_building_model(LOC_ID, TAPROOM)
SURFACE_BAKE.apply(CAND_R, SURFACE_BAKE.validate(BAKE_ROOM), "task-15")
check("apply bakes that model under its sidecar fix, waiting for a slot — and "
      "at the world size the diorama is placed at: the sidecar declares no "
      "width_m, so `diorama_max_m` falls back to the room rectangle's larger "
      "side, max(w 6.0, d 1.0) = 6.0, measured 'xz' like every room",
      BAKE_CALLS, [{"model": ROOM_MODEL.name,
                    "rotation": {"x": 0.0, "y": 0.0, "z": 0.0},
                    "wait_s": 300.0, "target_m": 6.0, "measure": "xz"}])
check("and drops the walk gate's cache for THIS location", FORGET_CALLS,
      [LOC_ID])
check("is_done reads the fresh lattice back",
      SURFACE_BAKE.is_done(CAND_R, SURFACE_BAKE.validate(BAKE_ROOM)), True)
check("so the room has dropped out of the candidate list",
      candidates(SURFACE_BAKE, BAKE_ROOM), [])
ROOM_META = location_model3d.read_sidecar(ROOM_MODEL)
ROOM_META["rotation"] = {"x": 0, "y": 90, "z": 0}
write_sidecar(ROOM_MODEL, ROOM_META)
check("turning the orientation dial makes the stored lattice stale — which "
      "reads as no surface, so the room is a candidate again",
      candidates(SURFACE_BAKE, BAKE_ROOM),
      [(f"room:{LOC_ID}/{TAPROOM}", "Crossroads Inn / Taproom")])
BAKE_CALLS.clear()
SURFACE_BAKE.apply(SURFACE_BAKE.find_candidates(
    SURFACE_BAKE.validate(BAKE_ROOM))[0], SURFACE_BAKE.validate(BAKE_ROOM),
    "task-16")
check("the fix is re-read at APPLY time, so the turned dial is what gets baked",
      BAKE_CALLS[-1]["rotation"], {"x": 0.0, "y": 90.0, "z": 0.0})
BAKE_CALLS.clear()
FORGET_CALLS.clear()
BAKE_REASON["value"] = "failed"
check_raises("a defect is an exception, not a finished step", RuntimeError,
             lambda: SURFACE_BAKE.apply(CAND_R, SURFACE_BAKE.validate(BAKE_ROOM),
                                        "task-17"),
             f"surface bake failed: room:{LOC_ID}/{TAPROOM}")
check("and nothing was invalidated", FORGET_CALLS, [])
BAKE_REASON["value"] = "busy"
check_raises("a Blender slot that never came free is LOAD — CandidateBusy, so "
             "the engine leaves the step pending without counting an attempt",
             CandidateBusy,
             lambda: SURFACE_BAKE.apply(CAND_R, SURFACE_BAKE.validate(BAKE_ROOM),
                                        "task-18"),
             f"room:{LOC_ID}/{TAPROOM}: no Blender slot")
check("the candidate is untouched by either", FORGET_CALLS, [])
BAKE_REASON["value"] = "ok"
from app.blender import retry_budget  # noqa: E402
from app.core.model_surface import budget_key  # noqa: E402
for _ in range(retry_budget.HOLD_AFTER):
    retry_budget.note(budget_key(ROOM_MODEL), "timeout")
BAKE_CALLS.clear()
check_raises("a bake the retry budget holds (three timeouts in a row) is "
             "CandidateBusy too — the step stays pending, no Blender is spent",
             CandidateBusy,
             lambda: SURFACE_BAKE.apply(CAND_R, SURFACE_BAKE.validate(BAKE_ROOM),
                                        "task-18b"),
             f"room:{LOC_ID}/{TAPROOM}: bake left due after a timeout — waiting before "
             "the next try")
check("and the bake was not called", BAKE_CALLS, [])
retry_budget.reset()

# ── [15] surface_bake over prop variants ────────────────────────────────────
print("[15] surface_bake prop_model")
BAKE_PROP = {"subject": "prop_model"}
check("the prop's one variant is one candidate, keyed on the STORE index",
      candidates(SURFACE_BAKE, BAKE_PROP), [(f"prop:{PROP}/0", "Oak Chair")])
VARIANT = props.add_variant(PROP)
VAR_GALLERY = props.model_gallery(PROP, VARIANT)
VAR_MODEL = VAR_GALLERY.new_path()
VAR_MODEL.write_bytes(b"glTF fake")
props.write_model_sidecar(VAR_MODEL, {
    "created_at": utc_now_iso(), "source": "generated", "format": "glb",
    "rig": "none", "tier": props.DEFAULT_TIER, "backend": "tr"})
VAR_GALLERY.select(VAR_MODEL.name, props.DEFAULT_TIER)
check("a second active variant is a second candidate",
      candidates(SURFACE_BAKE, BAKE_PROP),
      [(f"prop:{PROP}/0", "Oak Chair"),
       (f"prop:{PROP}/1", "Oak Chair (variant 1)")])
BAKE_CALLS.clear()
FORGET_CALLS.clear()
CAND_V = SURFACE_BAKE.find_candidates(SURFACE_BAKE.validate(BAKE_PROP))[1]
SURFACE_BAKE.apply(CAND_V, SURFACE_BAKE.validate(BAKE_PROP), "task-19")
check("apply bakes that VARIANT's mesh, at the variant's own world size: the "
      "fresh variant is the placeholder cube, so max(1.0, 1.0, 1.0) = 1.0, "
      "measured 'xyz' like every prop", BAKE_CALLS,
      [{"model": VAR_MODEL.name, "rotation": {"x": 0.0, "y": 0.0, "z": 0.0},
        "wait_s": 300.0, "target_m": 1.0, "measure": "xyz"}])
check("a prop does not know where it stands, so the whole cache goes",
      FORGET_CALLS, [""])
check("only the other variant is left to bake",
      candidates(SURFACE_BAKE, BAKE_PROP), [(f"prop:{PROP}/0", "Oak Chair")])

# ── [16] mesh_from_tpose offers the CHARACTER-capable backends, live ────────
print("[16] mesh_from_tpose parameters")


def backend_options():
    return [(f.key, f.kind, f.options, f.required)
            for f in MESH_FROM_TPOSE.params_schema]


check("one field offers every img2mesh backend without rig declarations",
      backend_options(),
      [("backend", "mesh_backend",
        [{"value": n, "label": n} for n in ("hy", "tr", "px")], True)])
MESH_INVENTORY.append({"name": "zz"})
check("the list is read live, so a backend configured while the server runs "
      "is offered without a restart",
      [o["value"] for o in backend_options()[0][2]], ["hy", "tr", "px", "zz"])
MESH_INVENTORY.pop()
check("a picked backend validates to itself",
      MESH_FROM_TPOSE.validate({"backend": "hy"}), {"backend": "hy"})
check_raises("a backend outside the offered list is refused", ValueError,
             lambda: MESH_FROM_TPOSE.validate({"backend": "gone"}),
             "invalid value for 'backend'")
check_raises("and so is no backend at all", ValueError,
             lambda: MESH_FROM_TPOSE.validate({}),
             "missing parameter 'backend'")

# ── [17] one candidate per (character, stored combination) ──────────────────
print("[17] mesh_from_tpose candidates")
FROM_TPOSE = {"backend": "hy"}
check("a world whose characters have meshes but no reference renders has "
      "nothing to do here — the render is the INPUT, not a by-product",
      candidates(MESH_FROM_TPOSE, FROM_TPOSE), [])
C = make_character("demo_c")
REFS = get_character_dir(C) / "model_refs"
REFS.mkdir(parents=True, exist_ok=True)
SIG_A = "0123456789ab"
SIG_STATE = f"{SIG_A}-s0f0f0f0f"
SIG_B = "fedcba987654"
for _sig in (SIG_A, SIG_STATE, SIG_B):
    (REFS / f"tpose_{_sig}.png").write_bytes(b"\x89PNG fake")
# A VIEW of the first combination, not a fourth one: `find_ref_image` only
# ever reads `tpose_<sig>`, so a mesh could never be generated for "back_…".
(REFS / f"tpose_back_{SIG_A}.png").write_bytes(b"\x89PNG fake")
check("the view render is not mistaken for a combination",
      sorted(subjects.character_tpose_signatures(C)),
      [SIG_A, SIG_B])
check("every render without a mesh is one candidate, keyed "
      "<character>:<signature> and labelled with the short signature",
      candidates(MESH_FROM_TPOSE, FROM_TPOSE),
      [(f"demo_c:{SIG_A}", "demo_c · 01234567"),
       (f"demo_c:{SIG_B}", "demo_c · fedcba98")])

# ── [18] apply meshes exactly that combination ─────────────────────────────
print("[18] mesh_from_tpose apply")
MESH_CALLS.clear()
CAND_B = MESH_FROM_TPOSE.find_candidates(
    MESH_FROM_TPOSE.validate(FROM_TPOSE))[1]
check("is_done is False while that signature has no mesh",
      MESH_FROM_TPOSE.is_done(CAND_B, MESH_FROM_TPOSE.validate(FROM_TPOSE)),
      False)
MESH_FROM_TPOSE.apply(CAND_B, MESH_FROM_TPOSE.validate(FROM_TPOSE), "task-20")
check("the producer ran once for THAT signature, unforced (the model is "
      "missing) and on the chosen backend", MESH_CALLS,
      [{"name": "demo_c", "force": False, "backend_glob": "hy",
        "signature": SIG_B}])
check("is_done reads the mesh of that exact signature back",
      MESH_FROM_TPOSE.is_done(CAND_B, MESH_FROM_TPOSE.validate(FROM_TPOSE)),
      True)
check("only the generated outfit dropped off — the other combination stays",
      candidates(MESH_FROM_TPOSE, FROM_TPOSE),
      [(f"demo_c:{SIG_A}", "demo_c · 01234567")])
MESH_CALLS.clear()
MESH_RESULT["value"] = {"ok": False, "error": "no_tpose_input"}
check_raises("a producer failure names the candidate — the step log is a list "
             "of combinations, and the bare error says nothing about which",
             RuntimeError,
             lambda: MESH_FROM_TPOSE.apply(
                 CAND_B, MESH_FROM_TPOSE.validate(FROM_TPOSE), "task-21"),
             f"demo_c:{SIG_B}: no_tpose_input")
MESH_RESULT["value"] = None
with model3d._lock:
    model3d._generating.add("demo_c")
check_raises("a character already being meshed is LOAD, not a defect",
             CandidateBusy,
             lambda: MESH_FROM_TPOSE.apply(
                 CAND_B, MESH_FROM_TPOSE.validate(FROM_TPOSE), "task-22"),
             "demo_c: model generation already running")
with model3d._lock:
    model3d._generating.discard("demo_c")

# ── [19] all img2mesh targets serve all subject kinds ─────────────
print("[19] unrigged mesh candidates and targets")
D = make_character("demo_d")                       # RIGS: generic
REFS_D = get_character_dir(D) / "model_refs"
REFS_D.mkdir(parents=True, exist_ok=True)
SIG_D = "d0d0d0d0d0d0"
(REFS_D / f"tpose_{SIG_D}.png").write_bytes(b"\x89PNG fake")
check("configured img2mesh targets have no rig filter",
      [subjects.is_img2mesh_backend(n) for n in ("hy", "tr", "px", "gone")],
      [True, True, True, False])
expected = [(f"demo_c:{SIG_A}", "demo_c · 01234567"),
            (f"demo_d:{SIG_D}", "demo_d · d0d0d0d0")]
for backend in ('hy', 'tr', 'px'):
    check(f"every img2mesh target serves all characters: {backend}",
          candidates(MESH_FROM_TPOSE, {"backend": backend}), expected)
_saved_inv = list(MESH_INVENTORY)
MESH_INVENTORY[:] = [b for b in MESH_INVENTORY if b["name"] != "tr"]
check("offline target keeps every candidate",
      [(subject_key(c.key), c.label) for c in MESH_FROM_TPOSE.find_candidates({"backend": "tr"})], expected)
MESH_INVENTORY[:] = _saved_inv
check("unconfigured target keeps candidates for explicit failure",
      [(subject_key(c.key), c.label) for c in MESH_FROM_TPOSE.find_candidates({"backend": "gone"})], expected)
write_mesh_sidecar(D, "hy")
check("model_replace hy -> tr selects the model by source",
      candidates(MODEL_REPLACE, {"subject": "character", "source_backend": "hy", "target_backend": "tr"}),
      [("character:demo_d", "demo_d")])
write_mesh_sidecar(C, "tr")
check("model_replace tr -> hy includes both character kinds",
      candidates(MODEL_REPLACE, {"subject": "character", "source_backend": "tr", "target_backend": "hy"}),
      [("character:demo_a", "demo_a"), ("character:demo_b", "demo_b"), ("character:demo_c", "demo_c")])
for subject, source, target in (('character', 'hy', 'px'), ('location', 'px', 'hy'), ('prop', 'px', 'tr')):
    params = {'subject': subject, 'source_backend': source, 'target_backend': target}
    check(f"img2mesh target validates for {subject}", MODEL_REPLACE.validate(params), params)
check_raises("an unconfigured target is refused", ValueError,
             lambda: MODEL_REPLACE.validate({"subject": "prop",
                                             "source_backend": "px",
                                             "target_backend": "gone"}),
             "target backend 'gone' is not a configured mesh backend")
check("an img2mesh target validates for a prop",
      MODEL_REPLACE.validate({"subject": "prop", "source_backend": "px",
                              "target_backend": "pz"}),
      {"subject": "prop", "source_backend": "px", "target_backend": "pz"})

# A configured offline mesh backend stays selectable; availability does not
# change the schema's validation options.
from types import SimpleNamespace
from unittest.mock import patch
with patch('app.imagegen.service.get_image_service', return_value=SimpleNamespace(backends=[
        SimpleNamespace(name='offline_mesh', instance_enabled=True, available=False,
                        MEDIA_TYPE='mesh', category='img2mesh')])):
    check('offline mesh backend remains selectable', real_mesh_backend_options(),
          [{'value': 'offline_mesh', 'label': 'offline_mesh'}])

# Queue additions: two prop variants, only index 1 lacks a front image, so
# exactly that indexed candidate is listed and its label says variant 2.
# Explicit mesh picks bypass routing even when no occasion can resolve.
from unittest.mock import patch
from app.core.improvements.base import Candidate
from app.core.improvements.types.face_retexture import FaceRetexture
from app.core import face_retexture

image_prop = props.create_prop(name='Sample prop')['id']
props.add_variant(image_prop)
variants = subjects.prop_variants(image_prop)
check('image fixture has two variants', [v['index'] for v in variants], [0, 1])
(props.prop_dir(image_prop, create=True) / props.source_name(variants[0]['stem'])).write_bytes(b'front')
# A rear image does not satisfy the missing-front test for variant 1.
(props.prop_dir(image_prop) / props.view_source_name(variants[1]['stem'], 'back')).write_bytes(b'back')
params = {'subject': 'prop_images'}
found = [c for c in FILL_MISSING.find_candidates(params) if c.key.startswith(f'prop:{image_prop}#')]
check('only variant without front is a candidate', [(subject_key(c.key), c.label) for c in found],
      [(f'prop:{image_prop}#1', 'Sample prop · variant 2')])
check('front source finishes the variant', FILL_MISSING.is_done(Candidate(f'prop:{image_prop}#0', ''), params), True)
check('missing front is unfinished', FILL_MISSING.is_done(found[0], params), False)


for subject, producer, ident in [('character_model', 'generate_character_model', 'demo_a'),
                                 ('building_model', 'generate_building_model', 'sample_location'),
                                 ('prop_model', 'generate_prop_model', 'sample_prop#1')]:
    calls = []
    with patch.object(subjects, producer, side_effect=lambda *args: calls.append(args)), \
         patch.object(subjects, 'default_mesh_backend', side_effect=AssertionError('explicit pick routed')):
        FILL_MISSING.apply(Candidate('subject:' + ident, ''),
                           {'subject': subject, 'mesh_backend': 'explicit'}, '')
    check('explicit backend reaches ' + subject, calls, [(ident, 'explicit')])

# The image helper calls the blocking producer with an empty prompt, the
# requested backend, image_only=True and the exact variant; failures release
# the guard, a concurrently filled front avoids a second generation.
image_calls = []
def record_prop_image(*args, **kwargs):
    image_calls.append((args, kwargs))
    return {'ok': True}
with patch.object(subjects, 'default_mesh_backend', return_value='routed'), \
     patch.object(subjects, 'prop_has_source', return_value=False), \
     patch.object(props, 'is_pending', return_value=False), \
     patch.object(props, '_generate', side_effect=record_prop_image):
    subjects.generate_prop_image('sample_prop#1', 'image_pick')
check('prop image producer arguments', image_calls,
      [(('sample_prop', '', '', 'image_pick', ''), {'image_only': True, 'variant': 1})])
check('prop image slot released', props._gen_key('sample_prop', 1, 'image_pick') in props._generating, False)
with patch.object(subjects, 'default_mesh_backend', return_value='routed'), \
     patch.object(subjects, 'prop_has_source', return_value=True), \
     patch.object(props, '_generate', side_effect=AssertionError('already filled')):
    subjects.generate_prop_image('sample_prop#1', '')
with patch.object(subjects, 'default_mesh_backend', return_value='routed'), \
     patch.object(subjects, 'prop_has_source', return_value=False), \
     patch.object(props, 'is_pending', return_value=False), \
     patch.object(props, '_generate', return_value={'ok': False, 'error': 'render failed'}):
    check_raises('prop image failure propagates', RuntimeError,
                 lambda: subjects.generate_prop_image('sample_prop#1', ''), 'render failed')

# Clothing forwards its image backend via the supported overrides argument.
from app.core import item_images
clothing_calls = []
with patch.object(subjects, 'clothing_image_done', return_value=False), \
     patch.object(item_images, 'generate_item_image_sync',
                  side_effect=lambda *args, **kwargs: clothing_calls.append((args, kwargs)) or True):
    subjects.generate_clothing_image('sample_item', 'image_pick')
check('clothing backend override reaches producer', clothing_calls,
      [(('sample_item',), {'overrides': {'backend': 'image_pick'}, 'raise_errors': True, 'track': False})])

# A no-route load leaves a prop pending; a route exhausted after a producer
# defect remains a failed attempt. Both paths must release the generation slot.
from app.imagegen.routing import NoRouteError
with patch.object(subjects, 'default_mesh_backend', return_value='routed'), \
     patch.object(subjects, 'prop_has_source', return_value=False), \
     patch.object(props, 'is_pending', return_value=False), \
     patch.object(props, '_generate', side_effect=NoRouteError('prop', [])):
    check_raises('prop no-route maps to busy', CandidateBusy,
                 lambda: subjects.generate_prop_image('sample_prop#1', ''))
route_failure = NoRouteError('prop', [])
route_failure.__cause__ = RuntimeError('render defect')
with patch.object(subjects, 'default_mesh_backend', return_value='routed'), \
     patch.object(subjects, 'prop_has_source', return_value=False), \
     patch.object(props, 'is_pending', return_value=False), \
     patch.object(props, '_generate', side_effect=route_failure):
    check_raises('prop exhausted route stays failure', NoRouteError,
                 lambda: subjects.generate_prop_image('sample_prop#1', ''))

# Auto with nothing routable on the "prop" occasion is load: busy before the
# producer runs, so no attempt is counted.
with patch.object(subjects, 'default_mesh_backend', return_value=''), \
     patch.object(subjects, 'prop_has_source', return_value=False), \
     patch.object(props, '_generate', side_effect=AssertionError('unroutable auto rendered')):
    check_raises('prop auto without route is busy', CandidateBusy,
                 lambda: subjects.generate_prop_image('sample_prop#1', ''))

# Two stored signatures, only 'worn' is current: all/legacy list two, current
# lists one, and a current outfit without a stored mesh lists none.
face = FaceRetexture()
with patch.object(subjects, 'characters', return_value=['demo_scope']), \
     patch.object(subjects, 'character_model_signatures', return_value={'worn', 'stored'}), \
     patch.object(model_refs, 'current_outfit_state', return_value=([], [], 'worn')), \
     patch.object(face_retexture, 'check', return_value={'ok': True}), \
     patch.object(face, 'is_done', return_value=False):
    check('face scope all includes both stored meshes',
          sorted(c.key.split(':')[2] for c in face.find_candidates({'scope': 'all'})), ['stored', 'worn'])
    check('legacy face scope means all', len(face.find_candidates({})), 2)
    check('face scope current includes only worn mesh',
          [c.key.split(':')[2] for c in face.find_candidates({'scope': 'current'})], ['worn'])
    with patch.object(model_refs, 'current_outfit_state', return_value=([], [], 'absent')):
        check('current scope intersects stored signatures', face.find_candidates({'scope': 'current'}), [])

print()
if FAILURES:
    print(f"FAILED {len(FAILURES)}/{CHECKED}: " + ", ".join(FAILURES))
    sys.exit(1)
print(f"All {CHECKED} checks OK")
