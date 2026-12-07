#!/usr/bin/env python3
"""The Hairstyles tab's backend (plan docs/superpowers/plans/2026-11-12-unified-worn-pieces.md Task 14,
Rulings P2/P3, the user's rule R1-R4; decision 2026-11-27: no ``base_hairstyle`` key, ``plain`` is
``garment_hair.in_plain_body``, and ``hairstyle_list`` freshness follows ``base_body.stored_base_of_head``):
the hair GET of a SELECTED hairstyle (``?item_id=``) with its Run-all estimate, the save-only Swing (R3),
the outfit set's hairstyle (D5), and the hairstyle list's ``plain`` / ``freshness`` rules.

Usage:
    ./.venv/bin/python scripts/smoke_hairstyles_tab.py

Runs against a THROWAWAY storage + instance directory with a copy of the repo's ``human`` package — no real
world, no hub, no GPU, no server. The characters and inventory routers are mounted on a bare FastAPI app with
real sessions (an admin and a player of Kai). ``garments.start_garment`` and ``figure_build.request`` are
recorders (nothing runs, nothing is built); the image service is a stub without a pool.

Fixture: Kai (human-roleplay, male, 180 cm) with a stored base set for his worn ``body`` hairstyle's base
signature B = ``base_identity("Kai", head="short black hair")`` (four view PNGs + sidecars + the base model
``model3d/<B>.glb``, rig mixamo); no ``base_hairstyle`` key in the profile; three hairstyles he owns:
  hair_kai_body  (mode body,     "short black hair")   — worn (in ``equipped_mesh_pieces.hair``);
  hair_kai_deck  (mode hairdeck, "long braided hair")  — not worn, never run;
  hair_kai_bun   (mode body,     "a bun")              — not worn, no stored base set for "a bun";
and Ana's hairstyle hair_ana (mode hairdeck). One saved outfit set of Kai, ``set1`` (no hairstyle).

EXPECTED, BY HAND FROM THE BRIEF AND app/core/garments.py (HUB_JOBS "hair:hairdeck" = {hairdeck 1, fit 0})
[1] GET /characters/Kai/hair (no query) — the worn hairstyle: item_id hair_kai_body, equipped True,
    hair_in_body True (its mode is body), plain True (``in_plain_body``: worn ``body`` hairstyle),
    stored_base True (stored front + base model for B), body_url the
    base model's url (``model3d.signature_model_url(Kai, B)``); ``run`` = the estimate of a body hairstyle:
    steps [], hub_jobs 0, note "Hair comes from the body mesh" (``garment_hair.HAIR_IN_BODY``), refit False.
[2] GET …/hair?item_id=hair_kai_deck — THAT hairstyle, not the worn one: item_id hair_kai_deck, equipped
    False, plain False, stored_base False (not a ``body`` hairstyle), hair_in_body False (its own mode,
    although the worn one is body), method "hairdeck",
    description "long braided hair", base_prompts None (not in the body); run: nothing made yet, so both
    steps from the first: steps ["hairdeck", "fit"], hub_jobs 1 + 0 = 1, note "hairdeck 1" (the 0-job fit is
    not named), refit False.
[3] GET …/hair?item_id=hair_kai_bun — an unworn body hairstyle: hair_in_body True, plain False,
    stored_base False (no stored base set for "a bun"), equipped False.
[4] GET …/hair?item_id=hair_ana (Ana's) -> 404; ?item_id=nothing -> 404; a player of Kai -> 403 (admin route).
[5] POST /characters/Kai/hair/motion {item_id hair_kai_deck, swing true, stiffness 1.5} (rule R3: settings
    saved on their own): 200 {swing true, stiffness 1.5} — no ``refit`` key — stored on hair_kai_deck
    (hair_swing "on", hair_stiffness 1.5) and ``garments.start_garment`` NOT called. The worn hairstyle
    hair_kai_body keeps no hair_swing.
[6] POST /inventory/characters/Kai/outfit-sets/set1/hairstyle {hairstyle hair_kai_deck} -> 200
    {outfit_id set1, hairstyle hair_kai_deck}; the preview route (GET …/outfit-sets/set1) names it; nothing
    is worn (equipped_mesh_pieces.hair still hair_kai_body) and no Build is requested. {hairstyle ""} -> 200,
    the set leaves the hair as it is (""). {hairstyle hair_ana} -> 400 (no hairstyle of Kai), set unchanged;
    unknown set -> 404; a player of Kai -> 403.
[7] A set deleted WHILE its hairstyle is set (review 10#3): a second set ``set2``; the route's existence check
    (its first ``get_character_outfits`` call) starts ``delete_character_outfit(Kai, set2)`` in another thread
    and waits 0.3 s for it. The delete takes ``keyed_lock("character_profile", Kai)``, which the route holds
    around check + write, so it is still running after 0.3 s -> True; the route writes the existing set2 ->
    200 {outfit_id set2, hairstyle hair_kai_deck}; then the delete runs. Kai's set ids afterwards: [set1] only —
    no phantom set.
[8] GET /characters/Kai/hairstyles (``garment_hair.hairstyle_list`` freshness + ``plain`` rules):
    - Before the HairDeck plain body is stored (only B for "short black hair" exists):
      order is worn first, then by id -> [hair_kai_body, hair_kai_bun, hair_kai_deck];
      hair_kai_body (mode ``body``, worn, stored_base_of_head("Kai", "short black hair") == B):
        worn True, plain True, freshness {state "current", reason ""};
      hair_kai_bun (mode ``body``, unworn, stored_base_of_head("Kai", "a bun") is None):
        worn False, plain False, freshness {state "missing", reason "Plain body with this hair not built yet"};
      hair_kai_deck (mode ``hairdeck``, unworn; its plain body is the buzz cut, owner decision 2026-12-07:
        DECK_HEAD = ``plain_head_for_item("Kai", hair_kai_deck)`` = "buzz…", stored_base_of_head("Kai", DECK_HEAD)
        is None): worn False, plain False, freshness {state "missing", reason "Plain body not built yet"}.
    - Stub a stored front named with that identity BALD_ID = ``base_identity("Kai", head=DECK_HEAD)``
      (``tpose_<BALD_ID>.png``) and its base model ``model3d/<BALD_ID>.glb`` (sha256 = BALD_SHA):
      ``stored_base_of_head("Kai", DECK_HEAD) == BALD_ID``, so HairDeck freshness now depends on fits on BALD_SHA:
        * no fit -> {state "missing", reason "No HairDeck fit yet"};
        * accepted HairDeck fit on an older body sha ("0" * 64) -> {state "stale", reason "Fitted on an older body"};
        * accepted HairDeck fit of the current fsig on BALD_SHA -> {state "current", reason ""};
      while hair_kai_bun stays {state "missing", reason "Plain body with this hair not built yet"}.
    - Wearing hair_kai_deck: ``plain`` is False on every entry (no ``body`` hairstyle is worn), while
      hair_kai_body stays ``current`` (its stored base B + GLB are still on disk) with ``worn`` False, ``plain``
      False (and ``GET /characters/Kai/hair?item_id=hair_kai_body`` reports ``stored_base`` True);
      ``GET /characters/Kai/hair`` also reports ``plain`` False, ``stored_base`` False for the worn HairDeck hairstyle.
    - Body hairstyle base-model check on hair_kai_bun (BUN_ID = ``base_identity("Kai", head="a bun")``):
      * stored front ``tpose_<BUN_ID>.png`` + sidecar WITHOUT a base model ``model3d/<BUN_ID>.glb`` ->
        ``hairstyle_list`` freshness stays {state "missing", reason "Plain body with this hair not built yet"} and
        ``GET /characters/Kai/hair?item_id=hair_kai_bun`` reports ``stored_base`` False;
      * adding ``model3d/<BUN_ID>.glb`` + sidecar -> ``hairstyle_list`` freshness becomes {state "current", reason ""}
        and ``GET /characters/Kai/hair?item_id=hair_kai_bun`` reports ``stored_base`` True.
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILS = []


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}"[:300] + ("" if ok else f" — expected {want!r}"[:300]))
    if not ok:
        FAILS.append(label)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="hairstyles-tab-") as tmp:
        root = Path(tmp)
        os.environ["STORAGE_DIR"] = str(root / "world")
        os.environ["INSTANCE_DIR"] = str(root / "instance")
        os.environ["ANIMATION_CLIPS_DIR"] = str(root / "clips")
        os.environ["ANIMATION_RIG_FILE"] = str(root / "reference.fbx")
        from app.core import paths
        paths.init(root / "world")
        paths.init_instance(root / "instance")
        world_cfg = paths.get_config_path()
        world_cfg.write_text(json.dumps({"packages": {"enabled": "human"}}))
        from app.core import config
        config.load(world_cfg, instance_path=root / "instance" / "config.json")
        from app.core import db
        db.init_schema()
        shutil.copytree(ROOT / "plugins" / "human", root / "plugins" / "human")
        from app.plugins.loader import discover_packages
        discover_packages(root / "plugins", force=True)

        from app.core import (base_body, figure_build, garment_hair, garment_store, garments, model3d, model_refs,
                              sessions, users)
        from app.core.keyed_lock import keyed_lock
        from app.models import inventory
        from app.models.character import (add_character_outfit, get_character_dir, get_character_profile,
                                          save_character_profile)
        requests = []
        figure_build.request = lambda name, trigger: requests.append((name, trigger)) or True
        model_refs.get_auto_kinds = lambda name: {}
        runs = []
        garments.start_garment = lambda name, item_id, **kw: runs.append((name, item_id, kw)) or {"started": True}
        from app.core import glb_delivery
        glb_delivery.delivery_path = lambda path, **kw: path   # no Blender for the stub GLB
        from app.imagegen import service
        service.get_image_service = lambda *a, **k: types.SimpleNamespace()

        human = {"template": "human-roleplay", "age": 30}
        check("create Kai", save_character_profile("Kai", {
            **human, "gender": "male", "height": 180, "character_appearance": "athletic",
            "body_slots": {"hair": {"length": "short", "color": "black"}}}, create_new=True), True)
        check("create Ana", save_character_profile("Ana", {
            **human, "gender": "female", "height": 168, "character_appearance": "slender"}, create_new=True), True)

        def style(item_id, owner, mode, text):
            inventory.add_item(name=text.capitalize(), category="garment", owner=owner, item_id=item_id,
                               prompt_fragment=text,
                               garment={"kind": "hair", "slot": "hair", "body_slot": "hair", "mesh_mode": mode,
                                        "description": text},
                               transferable=False, portable=False)
        style("hair_kai_body", "Kai", "body", "short black hair")
        style("hair_kai_deck", "Kai", "hairdeck", "long braided hair")
        style("hair_kai_bun", "Kai", "body", "a bun")
        style("hair_ana", "Ana", "hairdeck", "long blonde hair")
        with keyed_lock("character_profile", "Kai"):
            kai = get_character_profile("Kai")
            kai["equipped_mesh_pieces"] = {"hair": "hair_kai_body"}
            check("Kai wears hair_kai_body (no base_hairstyle)", save_character_profile("Kai", kai), True)
        set_id = add_character_outfit("Kai", {"id": "", "name": "Set one", "pieces": [], "remove_slots": []})

        bsig = base_body.base_signature("Kai")
        refs = model_refs.get_model_refs_dir("Kai")
        refs.mkdir(parents=True, exist_ok=True)
        for view in base_body.BASE_VIEWS:
            kind = base_body._kind(view)
            (refs / f"{kind}_{bsig}.png").write_bytes(f"png-{view}".encode())
            (refs / f"{kind}_{bsig}.json").write_text(json.dumps(
                {"base_signature": bsig, "base_identity": bsig}))
        mdir = get_character_dir("Kai") / "model3d"
        mdir.mkdir(parents=True, exist_ok=True)
        (mdir / f"{bsig}.glb").write_bytes(b"glb-Kai")
        (mdir / f"{bsig}.json").write_text(json.dumps({"base": True, "rig": "mixamo", "signature": bsig,
                                                       "format": "glb", "source": "generated"}))
        check("Kai on the pipeline with a base model", (base_body.is_base_pipeline("Kai"),
                                                        (base_body.base_model_info("Kai") or {}).get("status")),
              (True, "ready"))
        model_url = model3d.signature_model_url("Kai", bsig)

        tokens = {}
        for role in (users.ROLE_ADMIN, users.ROLE_USER):
            uid = users.create_user("demo-" + role, "temporary-smoke-password", role, allowed_characters=["Kai"])
            tokens[role] = sessions.create_session(uid)
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.routes.characters import router as characters_router
        from app.routes.inventory import router as inventory_router
        app = FastAPI()
        app.include_router(characters_router)
        app.include_router(inventory_router)
        with TestClient(app, raise_server_exceptions=False) as client:
            client.cookies.set(sessions.SESSION_COOKIE_NAME, tokens[users.ROLE_ADMIN])

            def hair(query=""):
                r = client.get("/characters/Kai/hair" + query)
                return r.status_code, (r.json() if r.status_code == 200 else {})

            # --- [1] ---------------------------------------------------------------------------------------------
            print("[1] GET /hair — the worn hairstyle")
            code, d = hair()
            check("200", code, 200)
            check("worn body hairstyle",
                  (d.get("item_id"), d.get("equipped"), d.get("hair_in_body"), d.get("plain"), d.get("stored_base")),
                  ("hair_kai_body", True, True, True, True))
            check("body_url = the base model", d.get("body_url"), model_url)
            check("run of a body hairstyle", d.get("run"),
                  {"steps": [], "hub_jobs": 0, "note": garment_hair.HAIR_IN_BODY, "refit": False})

            # --- [2] ---------------------------------------------------------------------------------------------
            print("[2] GET /hair?item_id=hair_kai_deck — the selected hairstyle")
            code, d = hair("?item_id=hair_kai_deck")
            check("200", code, 200)
            check("that hairstyle", (d.get("item_id"), d.get("equipped"), d.get("plain"), d.get("stored_base"),
                                     d.get("hair_in_body"), d.get("method"), d.get("description"),
                                     d.get("base_prompts")),
                  ("hair_kai_deck", False, False, False, False, "hairdeck", "long braided hair", None))
            check("its Run all", d.get("run"),
                  {"steps": ["hairdeck", "fit"], "hub_jobs": 1, "note": "hairdeck 1", "refit": False})

            # --- [3] ---------------------------------------------------------------------------------------------
            print("[3] GET /hair?item_id=hair_kai_bun — an unworn body hairstyle")
            code, d = hair("?item_id=hair_kai_bun")
            check("bun", (code, d.get("hair_in_body"), d.get("plain"), d.get("stored_base"), d.get("equipped")),
                  (200, True, False, False, False))

            # --- [4] ---------------------------------------------------------------------------------------------
            print("[4] refusals")
            check("Ana's hairstyle -> 404", hair("?item_id=hair_ana")[0], 404)
            check("unknown item -> 404", hair("?item_id=nothing")[0], 404)
            client.cookies.set(sessions.SESSION_COOKIE_NAME, tokens[users.ROLE_USER])
            check("player -> 403", client.get("/characters/Kai/hair?item_id=hair_kai_deck").status_code, 403)
            client.cookies.set(sessions.SESSION_COOKIE_NAME, tokens[users.ROLE_ADMIN])

            # --- [5] ---------------------------------------------------------------------------------------------
            print("[5] POST /hair/motion saves only (R3)")
            r = client.post("/characters/Kai/hair/motion",
                            json={"item_id": "hair_kai_deck", "swing": True, "stiffness": 1.5})
            check("200 {swing, stiffness}", (r.status_code, r.json()), (200, {"swing": True, "stiffness": 1.5}))
            deck = garment_hair.hairstyle_settings(inventory.get_item("hair_kai_deck"))
            check("stored on hair_kai_deck", (deck.get("hair_swing"), deck.get("hair_stiffness")), ("on", 1.5))
            check("no run started", runs, [])
            check("worn hairstyle untouched",
                  "hair_swing" in garment_hair.hairstyle_settings(inventory.get_item("hair_kai_body")), False)

            # --- [6] ---------------------------------------------------------------------------------------------
            print("[6] outfit set hairstyle (D5)")
            url = f"/inventory/characters/Kai/outfit-sets/{set_id}/hairstyle"
            r = client.post(url, json={"hairstyle": "hair_kai_deck"})
            check("200", (r.status_code, r.json()), (200, {"outfit_id": set_id, "hairstyle": "hair_kai_deck"}))
            preview = client.get(f"/inventory/characters/Kai/outfit-sets/{set_id}").json()
            check("preview names it", preview.get("hairstyle"), "hair_kai_deck")
            check("nothing worn, no Build", ((get_character_profile("Kai").get("equipped_mesh_pieces") or {}).get("hair"),
                                             requests), ("hair_kai_body", []))
            r = client.post(url, json={"hairstyle": "hair_ana"})
            check("Ana's -> 400", r.status_code, 400)
            check("set unchanged", client.get(f"/inventory/characters/Kai/outfit-sets/{set_id}").json().get("hairstyle"),
                  "hair_kai_deck")
            r = client.post(url, json={"hairstyle": ""})
            check("'' -> 200", (r.status_code, r.json().get("hairstyle")), (200, ""))
            check("set leaves the hair", client.get(f"/inventory/characters/Kai/outfit-sets/{set_id}").json()
                  .get("hairstyle"), "")
            check("unknown set -> 404", client.post("/inventory/characters/Kai/outfit-sets/nope/hairstyle",
                                                    json={"hairstyle": ""}).status_code, 404)

            # --- [7] ---------------------------------------------------------------------------------------------
            print("[7] a set deleted while its hairstyle is set")
            import threading
            from app.models import character as ch_mod
            set2 = add_character_outfit("Kai", {"id": "", "name": "Set two", "pieces": [], "remove_slots": []})
            real_get = ch_mod.get_character_outfits
            race = {}

            def racing_get(name):
                result = real_get(name)
                if "thread" not in race:
                    race["thread"] = threading.Thread(target=ch_mod.delete_character_outfit, args=("Kai", set2))
                    race["thread"].start()
                    race["thread"].join(0.3)
                    race["delete_waited"] = race["thread"].is_alive()
                return result

            ch_mod.get_character_outfits = racing_get
            try:
                r = client.post(f"/inventory/characters/Kai/outfit-sets/{set2}/hairstyle",
                                json={"hairstyle": "hair_kai_deck"})
            finally:
                ch_mod.get_character_outfits = real_get
            race["thread"].join(5)
            check("delete waited for the route's lock", race.get("delete_waited"), True)
            check("route wrote the existing set", (r.status_code, r.json()),
                  (200, {"outfit_id": set2, "hairstyle": "hair_kai_deck"}))
            check("no phantom set", [o.get("id") for o in real_get("Kai")], [set_id])

            client.cookies.set(sessions.SESSION_COOKIE_NAME, tokens[users.ROLE_USER])
            check("player -> 403", client.post(url, json={"hairstyle": "hair_kai_deck"}).status_code, 403)
            client.cookies.set(sessions.SESSION_COOKIE_NAME, tokens[users.ROLE_ADMIN])

            # --- [8] ---------------------------------------------------------------------------------------------
            print("[8] GET /hairstyles — plain and freshness per head's plain body")
            # owner decision 2026-12-07: a HairDeck hairstyle stands on the buzz-cut plain body in its colour
            deck_head = base_body.plain_head_for_item("Kai", inventory.get_item("hair_kai_deck"))
            check("deck head is a buzz key", deck_head.startswith("buzz"), True)
            bald_id = base_body.base_identity("Kai", head=deck_head)
            check("stored_base_of_head before bald front",
                  (base_body.stored_base_of_head("Kai", "short black hair"),
                   base_body.stored_base_of_head("Kai", "a bun"),
                   base_body.stored_base_of_head("Kai", deck_head)),
                  (bsig, None, None))
            rows = client.get("/characters/Kai/hairstyles").json()["hairstyles"]
            check("list before bald front",
                  [(e["id"], e["worn"], e["plain"], e["freshness"]) for e in rows],
                  [("hair_kai_body", True, True, {"state": "current", "reason": ""}),
                   ("hair_kai_bun", False, False,
                    {"state": "missing", "reason": "Plain body with this hair not built yet"}),
                   ("hair_kai_deck", False, False,
                    {"state": "missing", "reason": "Plain body not built yet"})])

            # Stub a stored front named with the bald identity + its base GLB: HairDeck freshness now depends on fits.
            (refs / f"tpose_{bald_id}.png").write_bytes(b"png-bald-front")
            (refs / f"tpose_{bald_id}.json").write_text(json.dumps(
                {"base_signature": bald_id, "base_identity": bald_id}))
            bald_bytes = b"glb-Kai-bald"
            bald_sha = hashlib.sha256(bald_bytes).hexdigest()
            (mdir / f"{bald_id}.glb").write_bytes(bald_bytes)
            (mdir / f"{bald_id}.json").write_text(json.dumps(
                {"base": True, "rig": "mixamo", "signature": bald_id, "format": "glb", "source": "generated"}))
            check("stored_base_of_head('Kai', deck_head) == bald_id",
                  base_body.stored_base_of_head("Kai", deck_head), bald_id)
            by_id = {e["id"]: e for e in client.get("/characters/Kai/hairstyles").json()["hairstyles"]}
            check("bald front stored, no fit -> No HairDeck fit yet",
                  by_id["hair_kai_deck"]["freshness"], {"state": "missing", "reason": "No HairDeck fit yet"})
            check("bun still missing its own plain body",
                  by_id["hair_kai_bun"]["freshness"],
                  {"state": "missing", "reason": "Plain body with this hair not built yet"})

            gdir = garment_store.garments_dir("Kai")
            (gdir / "hair_kai_deck_000000000001.glb").write_bytes(b"old-fit")
            garment_store.write_record(gdir / "hair_kai_deck_000000000001.json",
                                       {"accepted": True, "kind": "hair", "method": "hairdeck",
                                        "base_model_sha256": "0" * 64})
            by_id = {e["id"]: e for e in client.get("/characters/Kai/hairstyles").json()["hairstyles"]}
            check("older-body fit -> stale",
                  by_id["hair_kai_deck"]["freshness"], {"state": "stale", "reason": "Fitted on an older body"})

            fsig = garment_store.garment_fsig("Kai", "hair_kai_deck")
            (gdir / f"hair_kai_deck_{fsig}.glb").write_bytes(b"current-fit")
            garment_store.write_record(gdir / f"hair_kai_deck_{fsig}.json",
                                       {"accepted": True, "kind": "hair", "method": "hairdeck",
                                        "base_model_sha256": bald_sha})
            by_id = {e["id"]: e for e in client.get("/characters/Kai/hairstyles").json()["hairstyles"]}
            check("accepted fit on bald_sha -> current",
                  by_id["hair_kai_deck"]["freshness"], {"state": "current", "reason": ""})

            check("wear hair_kai_deck", garment_hair.wear_hairstyle("Kai", "hair_kai_deck", request=False), True)
            rows = client.get("/characters/Kai/hairstyles").json()["hairstyles"]
            check("HairDeck worn -> plain False everywhere, unworn body with stored base stays current",
                  [(e["id"], e["worn"], e["plain"], e["freshness"]["state"]) for e in rows],
                  [("hair_kai_deck", True, False, "current"),
                   ("hair_kai_body", False, False, "current"),
                   ("hair_kai_bun", False, False, "missing")])
            code, d = hair()
            check("GET /hair with HairDeck worn -> plain False, stored_base False",
                  (code, d.get("item_id"), d.get("equipped"), d.get("plain"), d.get("stored_base")),
                  (200, "hair_kai_deck", True, False, False))
            code, d = hair("?item_id=hair_kai_body")
            check("GET /hair for unworn hair_kai_body -> stored_base True",
                  (code, d.get("equipped"), d.get("plain"), d.get("stored_base")), (200, False, False, True))

            bun_id = base_body.base_identity("Kai", head="a bun")
            (refs / f"tpose_{bun_id}.png").write_bytes(b"png-bun-front")
            (refs / f"tpose_{bun_id}.json").write_text(json.dumps(
                {"base_signature": bun_id, "base_identity": bun_id}))
            with base_body._status_lock:
                base_body._stored_base_memo.clear()
            check("stored_base_of_head('Kai', 'a bun') == bun_id",
                  base_body.stored_base_of_head("Kai", "a bun"), bun_id)
            by_id = {e["id"]: e for e in client.get("/characters/Kai/hairstyles").json()["hairstyles"]}
            check("bun stored front without base model -> missing",
                  by_id["hair_kai_bun"]["freshness"],
                  {"state": "missing", "reason": "Plain body with this hair not built yet"})
            code, d = hair("?item_id=hair_kai_bun")
            check("bun GET /hair without base model -> stored_base False", (code, d.get("stored_base")), (200, False))

            (mdir / f"{bun_id}.glb").write_bytes(b"glb-Kai-bun")
            (mdir / f"{bun_id}.json").write_text(json.dumps(
                {"base": True, "rig": "mixamo", "signature": bun_id, "format": "glb", "source": "generated"}))
            by_id = {e["id"]: e for e in client.get("/characters/Kai/hairstyles").json()["hairstyles"]}
            check("bun stored front + base model -> current",
                  by_id["hair_kai_bun"]["freshness"], {"state": "current", "reason": ""})
            code, d = hair("?item_id=hair_kai_bun")
            check("bun GET /hair with base model -> stored_base True", (code, d.get("stored_base")), (200, True))

    if FAILS:
        print(f"\nFAIL ({len(FAILS)}): " + ", ".join(FAILS))
        return 1
    print("\nALL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
