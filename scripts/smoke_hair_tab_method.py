#!/usr/bin/env python3
"""The hair method (the Wardrobe hair row's mode since Task 11 of plan 2026-11-12-unified-worn-pieces; plan
docs/superpowers/plans/2026-11-09-hairdeck-hair.md, Task 5): the routes
POST /characters/{n}/hair/method, POST /characters/{n}/hair/colour,
GET /characters/{n}/garments/{item}/hairdeck/{image}, the ``method`` query of
the garment model route and the new keys of GET /characters/{n}/hair
(method, method_source, world_method, hairdeck, others, limits.hairdeck_fit).

Usage:
    ./.venv/bin/python scripts/smoke_hair_tab_method.py

Runs against a THROWAWAY storage + instance directory with a copy of the
repo's ``human`` package — no real world, no hub, no GPU, no Blender, no
server process. The characters router is mounted on a bare FastAPI app with
real sessions (pattern of smoke_garment_routes.py). The fixture body, base
views and base model are those of scripts/smoke_garment_chain.py (imported).
Stubs (as in smoke_garment_hairdeck_chain.py): the image service
(``generate_hair`` = recorder writing the seven files of a HairDeck job, its
``info.json`` with hair_color [0.4980392156862745, 0.3843137254901961,
0.2823529411764706] — the spike job's value; ``pool`` = one img2hair backend
"HairDeck"), ``garment_hairdeck.fit_hairdeck`` (recorder, always accepted),
``refine.decimate_to`` (copies) and ``garment_assembly.schedule`` (recorder).
The chain (``start_garment`` -> ``run_garment``), the fingerprints, the fit
records and the serving are REAL.

EXPECTED VALUES, DERIVED BY HAND FROM THE TASK BRIEF AND THE RULINGS
[1] Player session: POST /hair/method, POST /hair/colour, the HairDeck image
    route and the model route with ?method= answer 403; nothing is stored.
[2] GET /hair before any item: method "body", method_source "world",
    world_method "body" (schema default since the hair-from-body spec
    2026-11-11), hairdeck None, others [];
    limits.hairdeck_fit = the HairDeck gate constants as "le" chips:
    max_push_m 0.12, moved_share 0.90, icp_resid_p95_m 0.012.
[3] Method (plan 2026-11-12-unified-worn-pieces Task 13: the mode, colour,
    placement and motion are the worn HAIRSTYLE's — keys of its item's
    ``garment``; method_source is "hairstyle"): with no hairstyle POST
    /hair/method -> 404. POST /hairstyles {} -> 201 {item_id "hair_demo"}
    (the first hairstyle, text from the Appearance, mode the world default
    "body"), worn, one assembly schedule (wearing it). "bogus" -> 400, mode
    stays "body"; "hairdeck" -> 200 {method "hairdeck", method_source
    "hairstyle", item_id "hair_demo"}, the item's mesh_mode "hairdeck", a
    second schedule (the served hair follows the mode); GET says the same.
    "" -> {body, hairstyle} (the world default). The world default set to
    "hairdeck": "" -> {hairdeck, hairstyle}, GET world_method "hairdeck".
    World back to absent, the hairstyle "hairdeck".
[4] Colour: "#12345", "red", "#GGGGGG", "ff8000" -> 400 each; the
    hairstyle's hair_colour stays absent.
[5] POST /hair (wears "hair_demo" already, HairDeck: starts the REAL chain): ran
    hairdeck + fit -> generate_hair 1 call (seed 42), fit 1 call with
    colour_target None, colour_profile = the profile's "blonde" #d3b497 =
    (211/255, 180/255, 151/255), length_class "medium" (hair slot length).
    GET: garment.method "hairdeck", served_fsig = the
    current fsig F1, garment.fit accepted; hairdeck.status "accepted",
    attempt 1, seed 42, notes ["input_alpha"], attempts []; images input /
    prep / model_input all with a url, prep.model "HairDeck"; colour
    {target None, source "profile", auto "#7f6248", profile {name "blonde",
    hex "#d3b497"}, fitted = the fit record's colour {target "#d3b497",
    source "profile", name "blonde", applied True, ΔE 20.0 -> 0.0 (the stub's
    echo)}} (auto: 0.49804·255 = 127.0 -> 7f, 0.38431·255 = 98.0 -> 62,
    0.28235·255 = 72.0 -> 48). Image route:
    prep -> the job's prep.png bytes "prep.png-call1", input -> the profile
    picture's bytes, "bogus" -> 400, a traversal name -> 400/404 without the
    planted secret. others [] (the only other method, "body", has no fit).
[6] Colour "#FF8000" -> 200 {target "#ff8000", source "override"}, the hairstyle's
    hair_colour "#ff8000". GET: fsig F2 != F1, hairdeck.hsig unchanged, garment.fit
    "missing", stale_reasons ["base_changed", "colour_changed"] (the override's
    nearest name "ginger" is the new buzz-cut plain body, owner decision
    2026-12-07), served_fsig still F1.
    POST run {} -> re-fits WITHOUT a HairDeck call: generate_hair still 1,
    fit 2 with colour_target (1.0, 128/255, 0.0); GET: fit accepted, fit
    colour {target "#ff8000", source "override", name None, applied True,
    ΔE 20.0 -> 0.0}, stale_reasons [], served_fsig F2. Colour "" ->
    {target None, source "profile"} (Demo's hair is "blonde"); fsig = F1
    again, fit accepted (nothing to run: counts stay (1, 2)).
[7] Method "body" (the hair is in the body mesh; the edit chain this step
    switched to before is gone, hair-from-body spec 2026-11-11 Task 2):
    200 {body, hairstyle, hair_demo}, one assembly schedule; GET hair_in_body True,
    garment / hairdeck None and others [] although the item is still owned
    (item_id "hair_demo"); the plain model route is 404 (method body serves
    no fit), ?method=hairdeck still returns the F1 bytes (what HairDeck
    would serve with colour "", not the newer F2), the removed
    ?method=edit_chain and ?method=bogus are 400. "edit_chain" and
    "subtract" as POST /hair/method -> 400, the hairstyle keeps "body".
    Counts stay (1, 2): the switch generated nothing. Back to "hairdeck":
    served_fsig F1, others [], counts still (1, 2) — the kept fit is served
    with 0 jobs.
[8] Fix round 1 — a forced regenerate gives a NEW result: two POST run
    {step "hairdeck", force true, chain true} (the hair row's Regenerate:
    the step and the chain after it, ruling F13 d) send seeds 43 and 44 (the next seed after
    the highest the job record has seen: 42 -> 43 -> 44) to generate_hair;
    each re-fits ONLY the new seed — a regenerate's own seed is fitted first
    and published when it passes (ruling 2026-11-09): counts (1, 2) ->
    (2, 3) -> (3, 4).
    The hsig stays the same (it does not depend on the seed), the job
    record says seed 44, seeds [42, 43, 44]; the fsig stays F1 and the
    served fit is the F1 fit whose record has inputs.seed 44 and
    inputs.nohead_sha256 = sha256 of the job's hair_seed44_nohead.glb (the
    stub wrote "hair_seed44_nohead.glb-call3"); garment fit "accepted",
    hairdeck panel seed 44, job_seed 44, seeds_tried 3.
[9] Placement (user test 2026-11-09, finding 5): the panel shows
    hairdeck.placement {forward_m None, tilt_deg None, default_forward_m
    0.006 (garment_hairdeck.DEFAULT_FORWARD_M), limits {forward 0.03, tilt
    [-15, 30] (Ruling A85), up 0.03, width [0.5, 1.5]}} and the newest fit's
    placement as the stub reported it (auto: forward 0.006 default, tilt 2.5
    auto, hairline 1.636 against 1.635, landmark_source "profile"; no width
    and no up/down in the stub's report -> None). forward "abc", 0.031
    (> 0.03), tilt 30.5 (> 30), -15.5 (< -15), true, "nan", width 0.4
    (< 0.5), up 0.031 (> 0.03) -> 400 each, nothing stored. {forward_m
    0.004, tilt_deg "3"} -> 200 {width None, up None, 0.004, 3.0}, the hairstyle's
    hair_forward_m 0.004 / hair_tilt_deg 3.0; fsig F3 (neither F1 nor F2),
    hsig unchanged, fit "missing", stale ["placement_changed"], F1 served.
    POST run {} -> no HairDeck call, one fit per stored seed (42, 43, 44 ->
    3 fits, ruling 2026-11-09), the last called with forward_m 0.004 /
    tilt_deg 3.0; the served F3 record holds inputs.placement {0.004, 3.0}
    and placement.tilt_source "manual"; stale []. All three pass with the
    stub's push 0.01 -> the tie goes to the lower seed: F3's inputs.seed 42,
    panel seed 42, job_seed 44, seeds_tried 3. Reset {null, null} -> {None,
    None} (width / up None), both keys gone from the hairstyle, fsig F1 again — still "accepted": the F1
    fit (seed 44) stays fresh, its own seed file is unchanged.
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402

FAILS = []
JOB_FILES = ("hair_seed{s}_nohead.glb", "hair_seed{s}.glb", "chains_seed{s}.json", "cards_seed{s}.json",
             "info.json", "prep.png", "model_input.png")
HAIR_COLOR = [0.4980392156862745, 0.3843137254901961, 0.2823529411764706]


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}"[:300] + ("" if ok else f" — expected {want!r}"[:300]))
    if not ok:
        FAILS.append(label)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="hair-tab-method-") as tmp:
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

        import smoke_garment_chain as cx
        from app.blender import refine
        from app.core import (base_body, garment_assembly, garment_fit, garment_hairdeck, glb_mesh, sessions,
                              sync_topics, users)
        from app.core import garment_store as gs
        from app.core import garments
        from app.core.keyed_lock import keyed_lock
        from app.imagegen import service
        from app.models.character import (get_character_dir, get_character_images_dir, get_character_profile,
                                          save_character_profile)

        # --- stubs -------------------------------------------------------------
        HAIR_CALLS, FIT_CALLS, SCHEDULED = [], [], []
        backend = SimpleNamespace(name="HairDeck", MEDIA_TYPE="mesh", category="img2hair", instance_enabled=True,
                                  effective_cost=0, extra_params={"input_steps": 30})

        class FakeService:
            pool = SimpleNamespace(backends=[backend])

            def generate_hair(self, image_path, output_dir, *, backend_glob="", character_name="", params=None,
                              hub_stage=None):
                n = len(HAIR_CALLS) + 1
                seed = int((params or {}).get("seed"))
                HAIR_CALLS.append({"image": image_path, "seed": seed})
                files = []
                for pattern in JOB_FILES:
                    name = pattern.format(s=seed)
                    path = Path(output_dir) / name
                    if name == "info.json":
                        path.write_text(json.dumps({"ok": True, "notes": ["input_alpha"], "box": [1, 2, 3, 4],
                                                    "hair_color": HAIR_COLOR}))
                    else:
                        path.write_bytes(f"{name}-call{n}".encode())
                    files.append({"name": name, "mime": "application/octet-stream", "path": str(path)})
                return {"files": files, "backend": "HairDeck", "route": {"routing": {"occasion": "hair_mesh"}},
                        "job_id": f"job-{n}"}

        service.get_image_service = lambda: FakeService()

        def fit_stub(nohead_glb, proxy_glb, rigged_base_glb, *, colour_target, forward_m=None, tilt_deg=None,
                     colour_profile=None, length_class=None, chains_json=None, cards_json=None, swing=False):
            import smoke_garment_fit as fx
            FIT_CALLS.append({"colour_target": colour_target, "forward_m": forward_m, "tilt_deg": tilt_deg,
                              "colour_profile": colour_profile, "length_class": length_class})
            body = glb_mesh.body_arrays(rigged_base_glb)
            P, F = fx.cap(0.19, np.array([0.0, 1.58, 0.0]), n_el=9, nlon=24)
            names, J, W = garment_fit.hair_weights(P, body)
            garment = glb_mesh.GarmentMesh(
                positions=P, normals=garment_fit.vertex_normals(P, F), uvs=np.zeros((len(P), 2)),
                indices=np.asarray(F, np.int64).reshape(-1, 3), joints=J, weights=W, joint_names=names,
                material={"doubleSided": True}, colors=np.tile([0.3, 0.2, 0.1, 1.0], (len(P), 1)))
            m = {"max_push_m": 0.01, "moved_share": 0.3, "icp_resid_p95_m": 0.004}
            ok, reasons = garment_hairdeck.gate(m, length_class)
            # The real fit's report sections (garment_hairdeck._place_and_push, the colour), echoed from the call.
            colour = ({"method": "gain" if colour_target else "lab_transfer", "applied": True,
                       "delta_e_before": 20.0, "delta_e_after": 0.0} if colour_target or colour_profile else {})
            placement = {"forward_m": 0.006 if forward_m is None else forward_m,
                         "forward_source": "default" if forward_m is None else "manual",
                         "tilt_deg": 2.5 if tilt_deg is None else tilt_deg,
                         "tilt_source": "auto" if tilt_deg is None else "manual",
                         "tilt_solve": "solved" if tilt_deg is None else "manual", "rounds": 1,
                         "hairline_target_y": 1.635, "hairline_pushed_y": 1.636, "landmarks": None,
                         "landmark_source": "profile"}
            return garment_fit.FitResult(garment=garment, metrics=m, ok=ok, reasons=reasons,
                                         report={"placement": placement, "colour": colour})

        garment_hairdeck.fit_hairdeck = fit_stub

        def decimate_to(path_in, target_tris, out, merge_vertices=False, **_kw):
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_bytes(Path(path_in).read_bytes())
            return {"ok": True, "path": str(out), "tris": target_tris, "ratio": 0.5, "error": ""}

        refine.decimate_to = decimate_to
        garment_assembly.schedule = lambda name, signature=None: SCHEDULED.append((name, signature)) or True
        sync_topics.changed_at = lambda *a, **k: None

        # --- fixture -----------------------------------------------------------
        human = {"template": "human-roleplay", "gender": "female", "age": 30, "height": 168,
                 "character_appearance": "slender",
                 "body_slots": {"skin": {"tone": "light"}, "eyes": {"color": "blue"},
                                "build": {"type": "athletic"},
                                "hair": {"length": "medium", "color": "blonde"}}}
        check("create Demo", save_character_profile("Demo", human, create_new=True), True)
        images = get_character_images_dir("Demo")
        images.mkdir(parents=True, exist_ok=True)
        profile_png = cx.solid_png((50, 60, 70), 8)
        (images / "Demo_1.png").write_bytes(profile_png)
        with keyed_lock("character_profile", "Demo"):
            stored = get_character_profile("Demo")
            stored["profile_image"] = "Demo_1.png"
            check("profile image", save_character_profile("Demo", stored), True)
        cdir = get_character_dir("Demo")
        (cdir / "secret.png").write_bytes(b"SECRET-BYTES")
        refs, mdir = cdir / "model_refs", cdir / "model3d"
        b1 = base_body.base_signature("Demo")
        refs.mkdir(parents=True, exist_ok=True)
        unrigged, rigged = cx.base_bodies((200, 160, 140))
        (mdir / "unrigged").mkdir(parents=True, exist_ok=True)
        # the bald plain body (no hairstyle yet) and the buzz cuts the HairDeck hairstyle stands on (owner decision
        # 2026-12-07: blonde, then ginger = the nearest name of "#ff8000") — the same stand-in body under each identity
        for sig in (b1, base_body.base_identity("Demo", head="buzz:blonde"),
                    base_body.base_identity("Demo", head="buzz:ginger")):   # after the "#ff8000" override, [6]
            for v in base_body.BASE_VIEWS:
                stem = f"tpose_{sig}" if v == "front" else f"tpose_{v}_{sig}"
                (refs / f"{stem}.png").write_bytes(cx.png(cx.BASE))
                (refs / f"{stem}.json").write_text(json.dumps({"base_signature": sig, "base_identity": sig}))
            (mdir / "unrigged" / f"{sig}.glb").write_bytes(unrigged)
            (mdir / f"{sig}.glb").write_bytes(rigged)
            (mdir / f"{sig}.json").write_text(json.dumps({
                "base": True, "rig": "mixamo", "signature": sig, "format": "glb", "source": "generated"}))

        tokens = {}
        for role in (users.ROLE_ADMIN, users.ROLE_USER):
            uid = users.create_user("demo-" + role, "temporary-smoke-password", role,
                                    allowed_characters=["Demo"])
            tokens[role] = sessions.create_session(uid)

        def profile():
            return get_character_profile("Demo") or {}

        def style():
            """hair_demo's ``garment`` block ({} before it exists)."""
            from app.models.inventory import get_item
            return (get_item("hair_demo") or {}).get("garment") or {}

        def counts():
            return len(HAIR_CALLS), len(FIT_CALLS)

        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.routes.characters import router
        app = FastAPI()
        app.include_router(router)

        with TestClient(app, raise_server_exceptions=False) as client:
            def hair():
                r = client.get("/characters/Demo/hair")
                return r.json() if r.status_code == 200 else {"status": r.status_code, "text": r.text}

            def wait_idle():
                check("worker idle", garments.wait_idle(30), True)

            # --- [1] player --------------------------------------------------------
            print("[1] player session: the new routes answer 403")
            client.cookies.set(sessions.SESSION_COOKIE_NAME, tokens[users.ROLE_USER])
            for method, url, body in (("POST", "/characters/Demo/hair/method", {"method": "hairdeck"}),
                                      ("POST", "/characters/Demo/hair/colour", {"hex": "#ff8000"}),
                                      ("POST", "/characters/Demo/hair/placement", {"forward_m": 0.01}),
                                      ("GET", "/characters/Demo/garments/hair_demo/hairdeck/prep", None),
                                      ("GET", "/characters/Demo/garments/hair_demo/model?method=hairdeck", None)):
                r = client.request(method, url, json=body) if body is not None else client.request(method, url)
                check(f"player {method} {url}", r.status_code, 403)
            check("player stored nothing", style(), {})
            client.cookies.set(sessions.SESSION_COOKIE_NAME, tokens[users.ROLE_ADMIN])

            # --- [2] GET before the item -----------------------------------------
            print("[2] GET /hair before the item")
            h = hair()
            check("method keys", (h.get("method"), h.get("method_source"), h.get("world_method"),
                                  h.get("hairdeck"), h.get("others"), h.get("item_id")),
                  ("body", "world", "body", None, [], None))
            check("hairdeck limits", (h.get("limits") or {}).get("hairdeck_fit"),
                  {"max_push_m": {"op": "le", "value": 0.12}, "moved_share": {"op": "le", "value": 0.90},
                   "icp_resid_p95_m": {"op": "le", "value": 0.012}})

            # --- [3] method --------------------------------------------------------
            print("[3] POST /hair/method")
            r = client.post("/characters/Demo/hair/method", json={"method": "hairdeck"})
            check("no hairstyle 404", r.status_code, 404)
            r = client.post("/characters/Demo/hairstyles", json={})
            check("first hairstyle 201", (r.status_code, r.json()), (201, {"item_id": "hair_demo"}))
            check("worn, body, one schedule", ((profile().get("equipped_mesh_pieces") or {}).get("hair"),
                                               style().get("mesh_mode"), len(SCHEDULED)), ("hair_demo", "body", 1))
            r = client.post("/characters/Demo/hair/method", json={"method": "bogus"})
            check("bogus 400", (r.status_code, style().get("mesh_mode")), (400, "body"))
            r = client.post("/characters/Demo/hair/method", json={"method": "hairdeck"})
            check("hairdeck", (r.status_code, r.json()),
                  (200, {"method": "hairdeck", "method_source": "hairstyle", "item_id": "hair_demo"}))
            check("stored hairdeck", (style().get("mesh_mode"), len(SCHEDULED)), ("hairdeck", 2))
            h = hair()
            check("GET hairdeck", (h.get("method"), h.get("method_source")), ("hairdeck", "hairstyle"))
            r = client.post("/characters/Demo/hair/method", json={"method": ""})
            check("'' -> world", (r.status_code, r.json()),
                  (200, {"method": "body", "method_source": "hairstyle", "item_id": "hair_demo"}))
            config._CONFIG["base_body"] = {"hairstyle_default_mode": "hairdeck"}
            r = client.post("/characters/Demo/hair/method", json={"method": ""})
            check("'' -> world hairdeck", r.json(),
                  {"method": "hairdeck", "method_source": "hairstyle", "item_id": "hair_demo"})
            check("GET world_method", hair().get("world_method"), "hairdeck")
            config._CONFIG.pop("base_body", None)
            r = client.post("/characters/Demo/hair/method", json={"method": "hairdeck"})
            check("hairstyle hairdeck again", r.json(),
                  {"method": "hairdeck", "method_source": "hairstyle", "item_id": "hair_demo"})

            # --- [4] colour validation ---------------------------------------------
            print("[4] POST /hair/colour validation")
            for bad in ("#12345", "red", "#GGGGGG", "ff8000"):
                r = client.post("/characters/Demo/hair/colour", json={"hex": bad})
                check(f"colour {bad!r} 400", r.status_code, 400)
            check("hair_colour absent", "hair_colour" in style(), False)

            # --- [5] first HairDeck run ---------------------------------------------
            print("[5] POST /hair runs hairdeck + fit")
            r = client.post("/characters/Demo/hair", json={})
            check("create 202", (r.status_code, r.json()), (202, {"item_id": "hair_demo", "started": True,
                                                                  "queued": False, "position": 0,
                                                                  "behind": None}))
            wait_idle()
            check("counts", counts(), (1, 1))
            check("first call", (HAIR_CALLS[0]["seed"], FIT_CALLS[0]["colour_target"], FIT_CALLS[0]["forward_m"],
                                 FIT_CALLS[0]["tilt_deg"]), (42, None, None, None))
            check("first call profile colour / class",
                  (tuple(round(c, 5) for c in FIT_CALLS[0]["colour_profile"] or ()), FIT_CALLS[0]["length_class"]),
                  ((round(211 / 255, 5), round(180 / 255, 5), round(151 / 255, 5)), "medium"))
            f1 = gs.garment_fsig("Demo", "hair_demo")
            h = hair()
            g = h.get("garment") or {}
            check("garment", (g.get("method"), g.get("served_fsig"), (g.get("steps") or {}).get("fit", {}).get("status"),
                              g.get("failed")), ("hairdeck", f1, "accepted", None))
            hd = h.get("hairdeck") or {}
            check("hairdeck panel", (hd.get("status"), hd.get("attempt"), hd.get("seed"), hd.get("notes"),
                                     hd.get("attempts")), ("accepted", 1, 42, ["input_alpha"], []))
            imgs = hd.get("images") or {}
            check("image urls", {k: bool((v or {}).get("url")) for k, v in imgs.items()},
                  {"input": True, "prep": True, "model_input": True})
            check("prep tile meta", ((imgs.get("prep") or {}).get("model"), bool((imgs.get("prep") or {}).get("created_at"))),
                  ("HairDeck", True))
            check("colour auto", hd.get("colour"),
                  {"target": None, "source": "profile", "auto": "#7f6248",
                   "profile": {"name": "blonde", "hex": "#d3b497"},
                   "fitted": {"target": "#d3b497", "source": "profile", "name": "blonde", "applied": True,
                              "delta_e_before": 20.0, "delta_e_after": 0.0}})
            check("others none", h.get("others"), [])
            r = client.get((imgs.get("prep") or {}).get("url") or "/none")
            check("prep bytes", (r.status_code, r.content), (200, b"prep.png-call1"))
            r = client.get("/characters/Demo/garments/hair_demo/hairdeck/input")
            check("input bytes", (r.status_code, r.content == profile_png), (200, True))
            check("bogus image 400", client.get("/characters/Demo/garments/hair_demo/hairdeck/bogus").status_code, 400)
            for url in ("/characters/Demo/garments/hair_demo/hairdeck/..%2F..%2Fsecret",
                        "/characters/Demo/garments/..%2Fsecret/hairdeck/prep"):
                r = client.get(url)
                check(f"traversal {url}", (r.status_code in (400, 404), b"SECRET" in r.content), (True, False))

            # --- [6] colour change re-fits without HairDeck --------------------------
            print("[6] colour override re-fits from the cached job")
            hsig1 = hd.get("hsig")
            r = client.post("/characters/Demo/hair/colour", json={"hex": "#FF8000"})
            check("colour 200", (r.status_code, r.json()), (200, {"target": "#ff8000", "source": "override"}))
            check("stored colour", style().get("hair_colour"), "#ff8000")
            h = hair()
            g = h.get("garment") or {}
            f2 = g.get("fsig")
            check("fsig changed, hsig same", (f2 != f1, (h.get("hairdeck") or {}).get("hsig") == hsig1), (True, True))
            check("before re-fit", ((g.get("steps") or {}).get("fit", {}).get("status"), g.get("stale_reasons"),
                                    g.get("served_fsig")), ("missing", ["base_changed", "colour_changed"], f1))
            r = client.post("/characters/Demo/garments/hair_demo/run", json={})
            check("run 202", r.status_code, 202)
            wait_idle()
            check("no HairDeck call", counts(), (1, 2))
            check("colour target", FIT_CALLS[1]["colour_target"], (1.0, 128 / 255, 0.0))
            h = hair()
            g = h.get("garment") or {}
            fit = (g.get("steps") or {}).get("fit") or {}
            check("after re-fit", (fit.get("status"), fit.get("colour"), g.get("stale_reasons"), g.get("served_fsig")),
                  ("accepted", {"target": "#ff8000", "source": "override", "name": None, "applied": True,
                                "delta_e_before": 20.0, "delta_e_after": 0.0}, [], f2))
            r = client.post("/characters/Demo/hair/colour", json={"hex": ""})
            check("reset", (r.status_code, r.json()), (200, {"target": None, "source": "profile"}))
            g = hair().get("garment") or {}
            check("back to F1", (g.get("fsig"), (g.get("steps") or {}).get("fit", {}).get("status"), counts()),
                  (f1, "accepted", (1, 2)))

            # --- [7] the other method -----------------------------------------------
            print("[7] switch to body: the kept HairDeck fit is not served")
            SCHEDULED.clear()
            r = client.post("/characters/Demo/hair/method", json={"method": "body"})
            check("body", (r.status_code, r.json(), len(SCHEDULED)),
                  (200, {"method": "body", "method_source": "hairstyle", "item_id": "hair_demo"}, 1))
            h = hair()
            check("body tab", (h.get("hair_in_body"), h.get("item_id"), h.get("garment"), h.get("hairdeck"),
                               h.get("others")), (True, "hair_demo", None, None, []))
            f1_fit = gs.garment_path("Demo", "hair_demo", f1, "fit")
            murl = "/characters/Demo/garments/hair_demo/model"
            check("plain model 404", client.get(murl).status_code, 404)
            r = client.get(f"{murl}?method=hairdeck")
            check("hairdeck model = F1", (r.status_code, hashlib.sha256(r.content).hexdigest()),
                  (200, hashlib.sha256(f1_fit.read_bytes()).hexdigest()))
            for gone in ("edit_chain", "bogus"):
                check(f"{gone} model 400", client.get(f"{murl}?method={gone}").status_code, 400)
            for gone in ("edit_chain", "subtract"):
                r = client.post("/characters/Demo/hair/method", json={"method": gone})
                check(f"{gone} method 400", (r.status_code, style().get("mesh_mode")), (400, "body"))
            check("switch generated nothing", counts(), (1, 2))
            r = client.post("/characters/Demo/hair/method", json={"method": "hairdeck"})
            h = hair()
            check("back to hairdeck", (r.status_code, (h.get("garment") or {}).get("served_fsig"), h.get("others"),
                                       counts()), (200, f1, [], (1, 2)))

            # --- [8] forced regenerate: next seed ----------------------------------
            print("[8] forced HairDeck regenerate takes the next seed")
            hsig_before = (h.get("hairdeck") or {}).get("hsig")
            for n, want in ((1, (2, 3)), (2, (3, 4))):
                r = client.post("/characters/Demo/garments/hair_demo/run", json={"step": "hairdeck", "force": True,
                                                                                     "chain": True})
                check(f"forced {n} 202", r.status_code, 202)
                wait_idle()
                check(f"forced {n} counts", counts(), want)
            check("seeds sent", [c["seed"] for c in HAIR_CALLS], [42, 43, 44])
            folder = gs.hairdeck_dir("Demo", "hair_demo", hsig_before)
            job = gs.read_record(folder / gs.HAIRDECK_RECORD)
            check("job record", (job.get("accepted"), job.get("seed"), job.get("seeds"), job.get("attempt")),
                  (True, 44, [42, 43, 44], 1))
            check("nohead bytes", (folder / "hair_seed44_nohead.glb").read_bytes(), b"hair_seed44_nohead.glb-call3")
            h = hair()
            g = h.get("garment") or {}
            served = gs.accepted_fit("Demo", "hair_demo", base_model_sha=base_body.current_base("Demo")[1])
            rec = served[1] if served else {}
            check("served after regenerate",
                  ((h.get("hairdeck") or {}).get("hsig"), g.get("fsig"), g.get("served_fsig"),
                   (g.get("steps") or {}).get("fit", {}).get("status"), (h.get("hairdeck") or {}).get("seed"),
                   served[0].name if served else None, (rec.get("inputs") or {}).get("seed"),
                   (rec.get("inputs") or {}).get("nohead_sha256")),
                  (hsig_before, f1, f1, "accepted", 44, f"hair_demo_{f1}.glb", 44,
                   hashlib.sha256(b"hair_seed44_nohead.glb-call3").hexdigest()))
            check("panel seeds tried", ((h.get("hairdeck") or {}).get("seeds_tried"),
                                        (h.get("hairdeck") or {}).get("job_seed")), (3, 44))

            # --- [9] placement: forward / tilt re-fit without HairDeck --------------
            print("[9] placement re-fits from the cached job")
            pl = (hair().get("hairdeck") or {}).get("placement") or {}
            check("placement auto", (pl.get("forward_m"), pl.get("tilt_deg"), pl.get("default_forward_m"),
                                     pl.get("limits")),
                  (None, None, 0.006, {"forward_m": 0.03, "tilt_deg": [-15.0, 30.0], "up_m": 0.03,
                                       "width_scale": [0.5, 1.5]}))
            check("fitted (auto)", pl.get("fitted"),
                  {"forward_m": 0.006, "forward_source": "default", "tilt_deg": 2.5, "tilt_source": "auto",
                   "tilt_solve": "solved", "hairline_target_y": 1.635, "hairline_y": 1.636,
                   "landmark_source": "profile", "width_scale": None, "width_source": None,
                   "up_m": None, "up_source": None})
            for bad in ({"forward_m": "abc"}, {"forward_m": 0.031}, {"tilt_deg": 30.5}, {"tilt_deg": -15.5},
                        {"tilt_deg": True}, {"tilt_deg": "nan"}, {"width_scale": 0.4}, {"up_m": 0.031}):
                r = client.post("/characters/Demo/hair/placement", json=bad)
                check(f"placement {bad} 400", r.status_code, 400)
            check("nothing stored", ("hair_forward_m" in style(), "hair_tilt_deg" in style(), "hair_up_m" in style()),
                  (False, False, False))
            r = client.post("/characters/Demo/hair/placement", json={"forward_m": 0.004, "tilt_deg": "3"})
            check("placement 200", (r.status_code, r.json()),
                  (200, {"width_scale": None, "up_m": None, "forward_m": 0.004, "tilt_deg": 3.0}))
            check("stored placement", (style().get("hair_forward_m"), style().get("hair_tilt_deg")), (0.004, 3.0))
            h = hair()
            g = h.get("garment") or {}
            f3 = g.get("fsig")
            check("fsig changed, hsig same", (f3 not in (f1, f2), (h.get("hairdeck") or {}).get("hsig") == hsig1),
                  (True, True))
            check("before placement re-fit", ((g.get("steps") or {}).get("fit", {}).get("status"),
                                              g.get("stale_reasons"), g.get("served_fsig")),
                  ("missing", ["placement_changed"], f1))
            before = counts()
            r = client.post("/characters/Demo/garments/hair_demo/run", json={})
            check("run 202", r.status_code, 202)
            wait_idle()
            # Every stored seed (42, 43, 44) is fitted; all pass with the same push -> the lower seed, 42.
            check("no HairDeck call, one fit per stored seed", counts(), (before[0], before[1] + 3))
            check("fit got the placement", (FIT_CALLS[-1]["forward_m"], FIT_CALLS[-1]["tilt_deg"]), (0.004, 3.0))
            h = hair()
            g = h.get("garment") or {}
            served = gs.accepted_fit("Demo", "hair_demo", base_model_sha=base_body.current_base("Demo")[1])
            rec = served[1] if served else {}
            check("after placement re-fit", ((g.get("steps") or {}).get("fit", {}).get("status"),
                                             g.get("stale_reasons"), g.get("served_fsig"),
                                             (rec.get("inputs") or {}).get("placement"),
                                             (rec.get("placement") or {}).get("tilt_source")),
                  ("accepted", [], f3, {"forward_m": 0.004, "tilt_deg": 3.0}, "manual"))
            hd = h.get("hairdeck") or {}
            check("tie -> lower seed", ((rec.get("inputs") or {}).get("seed"), hd.get("seed"), hd.get("job_seed"),
                                        hd.get("seeds_tried")), (42, 42, 44, 3))
            r = client.post("/characters/Demo/hair/placement", json={"forward_m": None, "tilt_deg": None})
            check("placement reset", (r.status_code, r.json()),
                  (200, {"width_scale": None, "up_m": None, "forward_m": None, "tilt_deg": None}))
            check("reset: keys gone", ("hair_forward_m" in style(), "hair_tilt_deg" in style()), (False, False))
            g = hair().get("garment") or {}
            check("back to F1", (g.get("fsig"), (g.get("steps") or {}).get("fit", {}).get("status")), (f1, "accepted"))

        garments.wait_idle(30)

    print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL OK")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
