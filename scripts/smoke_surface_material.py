#!/usr/bin/env python3
"""Smoke: surface PBR material estimation, normalization, storage and routing.

Usage:
    ./.venv/bin/python -m scripts.smoke_surface_material

Runs WITHOUT the server, GPU or network against throwaway world, instance and
shared directories (``paths.init`` / ``paths.init_instance`` /
``paths.get_shared_dir`` are pinned BEFORE importing world modules).

Hand-derived expected values from the specification:

  (a) ``pbr_maps.flip_green`` (DirectX Y- → OpenGL Y+: G' = 255 - G):
        pixel (128,   0, 255) -> (128, 255 -   0, 255) = (128, 255, 255)
        pixel ( 10, 200,  30) -> ( 10, 255 - 200,  30) = ( 10,  55,  30)

  (b) ``pbr_maps.normalize_set`` on synthetic 4x4 inputs at size=4:
        - OpenGL source normal: green channel untouched -> (128, 0, 255) / (10, 200, 30)
        - DirectX source normal: green channel inverted -> (128, 255, 255) / (10, 55, 30)
        - ORM packing (R=ao, G=roughness, B=round(clamp(metalness, 0, 1) * 255)):
            ao = 190, roughness = 77
            metalness = 0.05 -> 0.05 * 255 = 12.75 -> round(12.75) = 13 -> (190, 77, 13)
            metalness = 0.0  -> 0.0  * 255 =  0.0  -> round(0.0)   =  0 -> (190, 77,  0)
        - Height PNG (16-bit grayscale, mode ``I;16``):
            16-bit source value 40000 at size=4 -> stays 40000 (uint16)
            8-bit source value 200 at size=4    -> 200 * 257 = 51400 (uint16)
        - Wrong map count (4 != 5) or non-square input (4x2) -> ``ValueError``.

  (c) Shared surface-texture storage & per-kind PBR mode in ``<shared>/surface_textures``:
        - Maps live in ``maps/<stem>/{basecolor,normal,orm,height}.png``; the
          ``maps`` subdirectory is NEVER counted as a version or kind.
        - ``maps_file`` resolves the 4 whitelisted names for an existing stem
          and refuses ``..``, unknown stems and unknown map names (``None``).
        - Default PBR mode is ``"relief"`` (no ``"pbr"`` key stored in ``kinds.json``):
          ``list_textures`` and ``assets.list_surface_textures`` keep ``url`` on
          the original colour file ``/assets/surface-textures/<filename>`` and
          emit ``maps: {normal, orm, height}`` + ``pbr: "relief"``.
        - ``"full"`` switches ``url`` to ``/assets/surface-textures/maps/<stem>/basecolor``
          and emits ``maps`` + ``pbr: "full"``.
        - ``"off"`` keeps ``url`` on the original file and omits both ``maps`` and ``pbr``.
        - Classes ``water``, ``ice`` and ``glow`` are ALWAYS effectively ``"off"``
          (no ``maps``, no ``pbr``, original ``url``) even when ``"full"`` is stored;
          ``admin_list`` reports ``pbr_mode == "full"`` and ``pbr_forced_off == True``.
        - ``set_kind_meta(kind, pbr="")`` (or ``"relief"``) removes the ``"pbr"`` key
          from ``kinds.json``; invalid values raise ``ValueError`` (route -> HTTP 400).

  (d) Material metalness repack without GPU:
        - Changing kind material to ``gloss`` (default metalness 0.05) rewrites
          only ORM blue to 13; changing to metalness 0.6 -> round(153.0) = 153;
          resetting to ``matte`` -> 0. R (190) and G (77) stay untouched.
        - ``delete_texture`` removes ``maps/<stem>/`` alongside the version.

  (e) Occasion & routing:
        - ``surface_material`` has ``category == "img2material"`` and
          ``requires_chain == True``; ``backend_fits`` accepts ``img2material``
          for ``surface_material`` ONLY and rejects it for every other occasion.
        - ``is_generator_backend`` excludes ``img2material``.
        - ``ImageService.estimate_material`` propagates ``NoRouteError`` on an
          empty chain, raises ``ValueError`` (no fallback) on an unavailable
          explicit glob, and submits via ``run_on_backend_channel`` with
          ``task_type="surface_material"``.
        - ``surface_textures._generate`` runs through ``run_routed("surface_texture", ...)``,
          stores ``route_meta`` in the version sidecar, runs text-to-material
          inline when ``surface_material`` is routed, and records a hub job
          failure's ``GatewayJobFailed`` text in ``pbr_error`` while keeping the
          colour texture.

  (f) ``OpenAIMaterialBackend``:
        - Schema with 1 required image slot -> available; 2 image slots ->
          unavailable; 1 optional slot -> unavailable.
        - Job delivering 5 results (n=0..4) returns 5 blobs in order; 4 results
          raises ``GatewayOutputError``.
"""
import hashlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from PIL import Image

FAILURES = []
CHECKS = 0


def check(label: str, actual, expected) -> None:
    global CHECKS
    CHECKS += 1
    ok = actual == expected
    print(f"  {'PASS' if ok else 'FAIL'} {label}: {actual!r}"
          + ("" if ok else f" (expected {expected!r})"))
    if not ok:
        FAILURES.append(label)


def check_raises(label: str, exc_type, fn) -> None:
    global CHECKS
    CHECKS += 1
    try:
        fn()
    except exc_type:
        print(f"  PASS {label}: raised {exc_type.__name__}")
        return
    except Exception as exc:
        print(f"  FAIL {label}: raised {type(exc).__name__} ({exc}) instead of {exc_type.__name__}")
        FAILURES.append(label)
        return
    print(f"  FAIL {label}: did not raise {exc_type.__name__}")
    FAILURES.append(label)


def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def synthetic_raw_maps(*, height_16bit: bool = True) -> list[bytes]:
    bc = np.full((4, 4, 3), (40, 80, 120), dtype=np.uint8)
    nm = np.full((4, 4, 3), (10, 200, 30), dtype=np.uint8)
    nm[0, 0] = (128, 0, 255)
    if height_16bit:
        ht_img = Image.fromarray(np.full((4, 4), 40000, dtype=np.uint16))
    else:
        ht_img = Image.fromarray(np.full((4, 4), 200, dtype=np.uint8), mode="L")
    rg_img = Image.fromarray(np.full((4, 4), 77, dtype=np.uint8), mode="L")
    ao_img = Image.fromarray(np.full((4, 4), 190, dtype=np.uint8), mode="L")
    return [
        png_bytes(Image.fromarray(bc)),
        png_bytes(Image.fromarray(nm)),
        png_bytes(ht_img),
        png_bytes(rg_img),
        png_bytes(ao_img),
    ]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="smoke-surface-mat-") as tmp:
        root = Path(tmp)
        world_dir = root / "world"
        inst_dir = root / "instance"
        shared_dir = root / "shared"
        clips_dir = root / "clips"
        for d in (world_dir, inst_dir, shared_dir, clips_dir):
            d.mkdir(parents=True, exist_ok=True)
        os.environ["ANIMATION_CLIPS_DIR"] = str(clips_dir)

        from app.core import paths
        paths.init(world_dir)
        paths.init_instance(inst_dir)
        paths.get_shared_dir = lambda: shared_dir  # type: ignore[assignment]

        from app.core import config, pbr_maps, surface_textures as st
        from app.imagegen import routing
        from app.imagegen.backends.openai_material import OpenAIMaterialBackend
        from app.imagegen.base import (
            GatewayJobFailed,
            GatewayOutputError,
            ImageBackend,
        )
        from app.imagegen.occasions import OCCASIONS, backend_fits, requires_chain
        from app.imagegen.routing import NoRouteError
        from app.imagegen.selection import BackendPool, is_generator_backend
        from app.imagegen.service import ImageService
        from fastapi import HTTPException
        from app.routes.assets import list_surface_textures
        from app.routes.world import _surface_texture_meta_sync

        print("(a) flip_green")
        src_px = np.array([[[128, 0, 255], [10, 200, 30]]], dtype=np.uint8)
        flipped = pbr_maps.flip_green(src_px)
        check("pixel (128,0,255) -> (128,255,255)", tuple(int(x) for x in flipped[0, 0]), (128, 255, 255))
        check("pixel (10,200,30) -> (10,55,30)", tuple(int(x) for x in flipped[0, 1]), (10, 55, 30))
        check("input array not mutated", tuple(int(x) for x in src_px[0, 1]), (10, 200, 30))

        print("\n(b) normalize_set on synthetic 4x4 inputs")
        raw16 = synthetic_raw_maps(height_16bit=True)
        out_gl = pbr_maps.normalize_set(raw16, normal_convention="opengl", metalness=0.05, size=4)
        nm_gl = np.asarray(Image.open(io.BytesIO(out_gl["normal"])))
        check("opengl normal [0,0] untouched", tuple(int(x) for x in nm_gl[0, 0]), (128, 0, 255))
        check("opengl normal [1,1] untouched", tuple(int(x) for x in nm_gl[1, 1]), (10, 200, 30))

        out_dx = pbr_maps.normalize_set(raw16, normal_convention="directx", metalness=0.05, size=4)
        nm_dx = np.asarray(Image.open(io.BytesIO(out_dx["normal"])))
        check("directx normal [0,0] green flipped", tuple(int(x) for x in nm_dx[0, 0]), (128, 255, 255))
        check("directx normal [1,1] green flipped", tuple(int(x) for x in nm_dx[1, 1]), (10, 55, 30))

        orm_05 = np.asarray(Image.open(io.BytesIO(out_dx["orm"])))
        check("orm R=ao(190), G=roughness(77), B=round(0.05*255)=13",
              tuple(int(x) for x in orm_05[0, 0]), (190, 77, 13))

        out_0 = pbr_maps.normalize_set(raw16, normal_convention="directx", metalness=0.0, size=4)
        orm_0 = np.asarray(Image.open(io.BytesIO(out_0["orm"])))
        check("orm metalness 0 -> B=0", tuple(int(x) for x in orm_0[0, 0]), (190, 77, 0))

        ht_16_img = Image.open(io.BytesIO(out_dx["height"]))
        ht_16_arr = np.asarray(ht_16_img)
        check("16-bit height stays 16-bit mode", ht_16_img.mode.startswith("I"), True)
        check("16-bit height value 40000 survives", int(ht_16_arr[2, 2]), 40000)

        raw8 = synthetic_raw_maps(height_16bit=False)
        out_h8 = pbr_maps.normalize_set(raw8, normal_convention="opengl", metalness=0.0, size=4)
        ht_8_img = Image.open(io.BytesIO(out_h8["height"]))
        ht_8_arr = np.asarray(ht_8_img)
        check("8-bit height saved as 16-bit PNG", ht_8_img.mode.startswith("I"), True)
        check("8-bit height 200 scaled x257 -> 51400", int(ht_8_arr[1, 1]), 51400)

        check_raises("wrong count (4 maps) raises ValueError", ValueError,
                     lambda: pbr_maps.normalize_set(raw16[:4], normal_convention="directx", metalness=0.0, size=4))
        nonsquare = list(raw16)
        nonsquare[0] = png_bytes(Image.new("RGB", (4, 2), (1, 2, 3)))
        check_raises("non-square map raises ValueError", ValueError,
                     lambda: pbr_maps.normalize_set(nonsquare, normal_convention="directx", metalness=0.0, size=4))
        mismatch = list(raw16)
        mismatch[4] = png_bytes(Image.new("L", (8, 8), 100))
        check_raises("dimension mismatch raises ValueError", ValueError,
                     lambda: pbr_maps.normalize_set(mismatch, normal_convention="directx", metalness=0.0, size=4))

        print("\n(c) storage in throwaway shared dir & safe maps_file")
        colour_png = png_bytes(Image.new("RGB", (16, 16), (90, 85, 80)))
        up = st.save_uploaded("cobble", colour_png, name="Cobble")
        check("uploaded cobble version", up.get("ok"), True)
        fname = up["filename"]
        stem = Path(fname).stem
        check("before maps: url points to original file",
              st.list_textures()[0]["url"], f"/assets/surface-textures/{fname}")
        check("before maps: no maps key", "maps" in st.list_textures()[0], False)

        class FakeMaterialBackend(ImageBackend):
            def __init__(self, name="tatami-hub", conv="directx", res=4):
                super().__init__(name, "https://gateway.invalid", 0, "openai_material", "MAT_SMOKE_")
                self.category = "img2material"
                self.normal_convention = conv
                self.material_resolution = res
                self._available = True
                self.instance_enabled = True
                self.calls = 0
                self.failure = None

            def check_availability(self):
                return self.available

            def _generate(self, prompt, negative, params):
                self.calls += 1
                if self.failure is not None:
                    raise self.failure
                return list(raw16)

        class FakeTextureBackend(ImageBackend):
            def __init__(self, name="flux-tex"):
                super().__init__(name, "https://gateway.invalid", 0, "openai_diffusion", "TEX_SMOKE_")
                self.category = "txt2img"
                self._available = True
                self.instance_enabled = True
                self.calls = 0

            def check_availability(self):
                return self.available

            def _generate(self, prompt, negative, params):
                self.calls += 1
                return [colour_png]

        mat_be = FakeMaterialBackend()
        tex_be = FakeTextureBackend()
        svc = object.__new__(ImageService)
        svc._pool = BackendPool([mat_be, tex_be])
        svc.enabled = True
        channel_tasks = []

        def fake_channel(backend, gen_fn, **kwargs):
            channel_tasks.append((backend.name, kwargs.get("task_type")))
            return gen_fn()

        svc.run_on_backend_channel = fake_channel

        with patch("app.imagegen.service.get_image_service", return_value=svc), \
             patch("app.imagegen.service.media_generation_enabled", return_value=True), \
             patch.object(routing, "_rules", side_effect=lambda occ: ["tatami-hub"] if occ == "surface_material" else ["flux-tex"]):
            res = st._generate_maps("cobble", st._dir() / fname)
            check("_generate_maps succeeded", res.get("ok"), True)

        check("channel task_type is surface_material", channel_tasks[-1], ("tatami-hub", "surface_material"))
        check("maps subdir not counted as a kind", st.library_kinds(), {"cobble"})
        check("maps subdir not counted as a version", [p.name for p in st._files_by_kind()["cobble"]], [fname])
        check("version_maps lists all 4 files",
              list(st.version_maps(fname).keys()), ["basecolor", "normal", "orm", "height"])
        check("maps_file resolves valid map", st.maps_file(stem, "normal") is not None, True)
        check("maps_file refuses '..' in stem", st.maps_file("..", "normal"), None)
        check("maps_file refuses '../stem'", st.maps_file(f"../{stem}", "normal"), None)
        check("maps_file refuses '..' in name", st.maps_file(stem, ".."), None)
        check("maps_file refuses unknown stem", st.maps_file("cobble_9999999999", "normal"), None)
        check("maps_file refuses unknown name", st.maps_file(stem, "metalness"), None)
        check("maps_file refuses extension in name", st.maps_file(stem, "normal.png"), None)
        check("original colour file still served by file_by_name", st.file_by_name(fname) is not None, True)

        expected_maps = {
            "normal": f"/assets/surface-textures/maps/{stem}/normal",
            "orm": f"/assets/surface-textures/maps/{stem}/orm",
            "height": f"/assets/surface-textures/maps/{stem}/height",
        }
        check("default pbr_mode is relief", st.pbr_mode("cobble"), "relief")
        check("default has no 'pbr' key in kinds.json",
              "pbr" in (st.get_kind_meta().get("cobble") or {}), False)
        check("effective_pbr_mode without maps is off",
              st.effective_pbr_mode("cobble", False), "off")
        check("effective_pbr_mode with maps defaults to relief",
              st.effective_pbr_mode("cobble", True), "relief")

        client_entry = st.list_textures()[0]
        check("default relief: list_textures url -> original file",
              client_entry["url"], f"/assets/surface-textures/{fname}")
        check("default relief: list_textures pbr -> 'relief'",
              client_entry.get("pbr"), "relief")
        check("default relief: list_textures maps dict",
              client_entry.get("maps"), expected_maps)
        asset_entry = list_surface_textures()[0]
        check("assets route whitelist passes maps through", asset_entry.get("maps"), expected_maps)
        check("assets route whitelist passes pbr through", asset_entry.get("pbr"), "relief")
        check("assets route url in relief is original file",
              asset_entry.get("url"), f"/assets/surface-textures/{fname}")

        admin_kind = st.admin_list()[0]
        check("admin_list default pbr_mode is relief", admin_kind.get("pbr_mode"), "relief")
        check("admin_list matte pbr_forced_off is False", admin_kind.get("pbr_forced_off"), False)
        admin_ver = admin_kind["versions"][0]
        check("admin_list carries map names", admin_ver.get("maps"), ["basecolor", "normal", "orm", "height"])
        check("admin_list carries pbr backend", (admin_ver.get("pbr") or {}).get("backend"), "tatami-hub")
        check("admin_list pbr_error cleared", admin_ver.get("pbr_error"), "")

        # Mode 'full': delit basecolor + maps + pbr 'full'
        st.set_kind_meta("cobble", pbr="full")
        check("kinds.json stores 'full'", (st.get_kind_meta().get("cobble") or {}).get("pbr"), "full")
        full_entry = st.list_textures()[0]
        check("full: list_textures url -> delit basecolor",
              full_entry["url"], f"/assets/surface-textures/maps/{stem}/basecolor")
        check("full: list_textures pbr -> 'full'", full_entry.get("pbr"), "full")
        check("full: list_textures maps dict", full_entry.get("maps"), expected_maps)
        full_asset = list_surface_textures()[0]
        check("full: assets route url -> delit basecolor",
              full_asset["url"], f"/assets/surface-textures/maps/{stem}/basecolor")
        check("full: assets route pbr -> 'full'", full_asset.get("pbr"), "full")
        check("admin_list pbr_mode -> 'full'", st.admin_list()[0].get("pbr_mode"), "full")

        # Mode 'off': original url, no maps, no pbr
        st.set_kind_meta("cobble", pbr="off")
        check("kinds.json stores 'off'", (st.get_kind_meta().get("cobble") or {}).get("pbr"), "off")
        off_entry = st.list_textures()[0]
        check("off: list_textures url -> original file",
              off_entry["url"], f"/assets/surface-textures/{fname}")
        check("off: list_textures omits maps", "maps" in off_entry, False)
        check("off: list_textures omits pbr", "pbr" in off_entry, False)
        off_asset = list_surface_textures()[0]
        check("off: assets route omits maps", "maps" in off_asset, False)
        check("off: assets route omits pbr", "pbr" in off_asset, False)
        check("admin_list pbr_mode -> 'off'", st.admin_list()[0].get("pbr_mode"), "off")

        # Classes water / ice / glow with stored 'full' are always effectively 'off'
        st.set_kind_meta("cobble", pbr="full")
        for forced_cls in ("water", "ice", "glow"):
            st.set_kind_meta("cobble", material={"class": forced_cls})
            check(f"{forced_cls} with stored full: pbr_mode stays 'full'",
                  st.pbr_mode("cobble"), "full")
            check(f"{forced_cls} with stored full: effective_pbr_mode is 'off'",
                  st.effective_pbr_mode("cobble", True), "off")
            fe = st.list_textures()[0]
            check(f"{forced_cls} with stored full: url is original",
                  fe["url"], f"/assets/surface-textures/{fname}")
            check(f"{forced_cls} with stored full: no maps", "maps" in fe, False)
            check(f"{forced_cls} with stored full: no pbr", "pbr" in fe, False)
            f_adm = st.admin_list()[0]
            check(f"{forced_cls}: admin_list pbr_mode is 'full'", f_adm.get("pbr_mode"), "full")
            check(f"{forced_cls}: admin_list pbr_forced_off is True", f_adm.get("pbr_forced_off"), True)

        # Reset material back to matte, verify '' clears stored pbr entry, and invalid modes are rejected
        st.set_kind_meta("cobble", material={"class": "matte"})
        check("matte restores effective_pbr_mode 'full'", st.effective_pbr_mode("cobble", True), "full")
        st.set_kind_meta("cobble", pbr="")
        check("pbr='' removes 'pbr' key from kinds.json",
              "pbr" in (st.get_kind_meta().get("cobble") or {}), False)
        check("pbr='' resets pbr_mode to 'relief'", st.pbr_mode("cobble"), "relief")
        st.set_kind_meta("cobble", pbr="full")
        st.set_kind_meta("cobble", pbr="relief")
        check("pbr='relief' removes 'pbr' key from kinds.json",
              "pbr" in (st.get_kind_meta().get("cobble") or {}), False)
        check_raises("invalid pbr mode raises ValueError", ValueError,
                     lambda: st.set_kind_meta("cobble", pbr="metallic"))
        check_raises("non-string pbr mode raises ValueError", ValueError,
                     lambda: st.set_kind_meta("cobble", pbr=42))

        def _call_bad_route():
            try:
                _surface_texture_meta_sync("cobble", {"pbr": "metallic"})
            except HTTPException as exc:
                if exc.status_code == 400:
                    raise ValueError(exc.detail) from exc
                raise

        check_raises("meta route maps invalid pbr to HTTP 400", ValueError, _call_bad_route)

        print("\n(d) repack ORM metalness on material change & delete cleanup")
        calls_before_repack = mat_be.calls
        st.set_kind_meta("cobble", material={"class": "gloss", "metalness": 0.05})
        orm_path = st.maps_file(stem, "orm")
        assert orm_path is not None
        orm_px = np.asarray(Image.open(orm_path))
        check("gloss 0.05 repacks B=13 without GPU",
              (tuple(int(x) for x in orm_px[0, 0]), mat_be.calls),
              ((190, 77, 13), calls_before_repack))
        st.set_kind_meta("cobble", material={"class": "gloss", "metalness": 0.6})
        orm_px_60 = np.asarray(Image.open(orm_path))
        check("gloss 0.6 repacks B=153, R/G preserved",
              tuple(int(x) for x in orm_px_60[2, 3]), (190, 77, 153))
        st.set_kind_meta("cobble", material={"class": "matte"})
        orm_px_0 = np.asarray(Image.open(orm_path))
        check("matte repacks B=0, R/G preserved",
              tuple(int(x) for x in orm_px_0[1, 2]), (190, 77, 0))

        print("\n(e) occasion, routing, text-to-material and error recording")
        check("surface_material category is img2material",
              OCCASIONS["surface_material"]["category"], "img2material")
        check("surface_material requires_chain is True", requires_chain("surface_material"), True)
        mat_kind = {"media": "image", "category": "img2material", "ref_slot_count": 1}
        check("img2material fits surface_material", backend_fits("surface_material", mat_kind), True)
        other_fits = [oid for oid in OCCASIONS if oid != "surface_material" and backend_fits(oid, mat_kind)]
        check("img2material rejected by all other occasions", other_fits, [])
        for bad_cat in ("txt2img", "img2img", "upscale", "inpaint"):
            check(f"{bad_cat} rejected by surface_material",
                  backend_fits("surface_material", {"media": "image", "category": bad_cat, "ref_slot_count": 1}),
                  False)
        check("is_generator_backend excludes img2material", is_generator_backend(mat_be), False)

        with patch("app.imagegen.service.media_generation_enabled", return_value=True), \
             patch.object(routing, "_rules", return_value=[]):
            check_raises("empty surface_material chain raises NoRouteError", NoRouteError,
                         lambda: svc.estimate_material(colour_png))
            check_raises("unavailable explicit glob raises ValueError", ValueError,
                         lambda: svc.estimate_material(colour_png, backend_glob="missing-backend"))

        # Text-to-material inline at the end of routed _generate + pbr_error when hub job fails
        with patch("app.imagegen.service.get_image_service", return_value=svc), \
             patch("app.imagegen.service.media_generation_enabled", return_value=True), \
             patch.object(routing, "_rules", side_effect=lambda occ: ["tatami-hub"] if occ == "surface_material" else ["flux-tex"]):
            gen_ok = st._generate("granite", "", "top-down granite", "")
            check("routed surface_texture _generate succeeded", gen_ok.get("ok"), True)
            g_file = gen_ok["filename"]
            g_meta = json.loads((st._dir() / g_file).with_suffix(".json").read_text(encoding="utf-8"))
            check("sidecar carries routing occasion",
                  (g_meta.get("routing") or {}).get("occasion"), "surface_texture")
            check("inline text-to-material wrote maps",
                  list(st.version_maps(g_file).keys()), ["basecolor", "normal", "orm", "height"])

            # Now simulate a GatewayJobFailed on a new version: colour texture stays, pbr_error recorded.
            mat_be.failure = GatewayJobFailed("tatami-hub", "job-77", "failed", "CUDA out of memory")
            gen_partial = st._generate("slate", "", "top-down slate", "")
            check("colour texture succeeds despite maps failure", gen_partial.get("ok"), True)
            s_file = gen_partial["filename"]
            check("colour file exists on disk", (st._dir() / s_file).is_file(), True)
            s_meta = json.loads((st._dir() / s_file).with_suffix(".json").read_text(encoding="utf-8"))
            check("GatewayJobFailed text recorded in pbr_error",
                  "CUDA out of memory" in (s_meta.get("pbr_error") or ""), True)
            mat_be.failure = None
            mat_be._cooldown_until = 0.0
            mat_be._available = True

        # delete_texture cleans up maps/<stem>/
        check("delete_texture removes cobble version", st.delete_texture("cobble", fname), True)
        check("cobble maps directory removed", (st._dir() / "maps" / stem).exists(), False)

        # Config bridge loads OpenAIMaterialBackend fields via SKILL_IMAGEGEN_{N}_*
        entries = [{
            "name": "Comfy-Tatami",
            "api_type": "openai_material",
            "category": "img2material",
            "enabled": True,
            "api_url": "https://gateway.invalid",
            "api_key": "secret-token",
            "model": "Comfy-Tatami",
            "normal_convention": "opengl",
            "material_resolution": 2048,
        }]
        with patch.dict(os.environ, {}, clear=False), patch.object(config, "get", return_value=entries):
            config._flatten_to_env({"image_generation": {"backends": entries}})
            loader_svc = object.__new__(ImageService)
            loaded = {b.name: b for b in loader_svc._load_instances()}
            check("loaded OpenAIMaterialBackend category", loaded["Comfy-Tatami"].category, "img2material")
            check("loaded normal_convention", loaded["Comfy-Tatami"].normal_convention, "opengl")
            check("loaded material_resolution", loaded["Comfy-Tatami"].material_resolution, 2048)

        print("\n(f) OpenAIMaterialBackend schema gate & 5-result contract")

        class FakeResponse:
            def __init__(self, data=None, content=b"", code=200):
                self._data = data
                self.content = content
                self.status_code = code

            def json(self):
                return self._data

            def raise_for_status(self):
                if self.status_code != 200:
                    raise RuntimeError(f"HTTP {self.status_code}")

        hub = OpenAIMaterialBackend(
            "tatami", "https://gateway.invalid", 1, "MAT_BACKEND_SMOKE_",
            normal_convention="directx", material_resolution=2048,
        )
        hub.api_key = "fixture-token"
        hub.model = "Comfy-Tatami"
        hub.poll_interval = 0

        one_slot_schema = {
            "images": [{"name": "input_image", "required": True}],
            "params": [{"name": "input_resolution"}, {"name": "input_seamless"}],
        }
        two_slot_schema = {
            "images": [
                {"name": "input_image", "required": True},
                {"name": "extra_image", "required": True},
            ],
            "params": [],
        }
        optional_slot_schema = {
            "images": [{"name": "input_image", "required": False}],
            "params": [],
        }

        with patch("app.imagegen.backends.openai_material.requests.get",
                   return_value=FakeResponse(one_slot_schema)):
            check("one required image slot -> available", hub.check_availability(), True)
            check("backend marked available", hub.available, True)

        with patch("app.imagegen.backends.openai_material.requests.get",
                   return_value=FakeResponse(two_slot_schema)):
            check("two image slots -> unavailable", hub.check_availability(), False)
            check("backend marked unavailable", hub.available, False)

        with patch("app.imagegen.backends.openai_material.requests.get",
                   return_value=FakeResponse(optional_slot_schema)):
            check("optional image slot -> unavailable", hub.check_availability(), False)

        with patch("app.imagegen.backends.openai_material.requests.get",
                   return_value=FakeResponse(one_slot_schema)):
            check("re-verified one required slot", hub.check_availability(), True)

        sent_payloads = []

        def fake_submit(backend, url, payload, kind, **kwargs):
            sent_payloads.append(payload)
            return "job-tatami-1"

        five_results = [
            {"n": i, "mime": "image/png", "url": f"/v1/jobs/job-tatami-1/result/{i}",
             "sha256": hashlib.sha256(raw16[i]).hexdigest()}
            for i in range(5)
        ]

        def fake_poll_5(backend, job_id, **kwargs):
            return kwargs["on_done"]({
                "results": list(reversed(five_results)),  # out-of-order list sorted by n=0..4
                "input_images": [{"sha256": hashlib.sha256(colour_png).hexdigest()}],
            }, 1.0)

        def fake_download(backend, url, **kwargs):
            idx = int(url.rsplit("/", 1)[-1])
            return FakeResponse(content=raw16[idx])

        with patch("app.imagegen.backends.openai_material.submit_job", side_effect=fake_submit), \
             patch("app.imagegen.backends.openai_material.poll_job", side_effect=fake_poll_5), \
             patch("app.imagegen.backends.openai_material.download_result", side_effect=fake_download):
            got_blobs = hub._generate("", "", {"image_bytes": colour_png})
            check("5 results returned in fixed order 0..4", got_blobs, raw16)
            check("sent only schema-declared params",
                  sent_payloads[-1]["params"],
                  {"input_resolution": 2048, "input_seamless": True})
            check("sent input_image slot", list(sent_payloads[-1]["images"].keys()), ["input_image"])

        def fake_poll_4(backend, job_id, **kwargs):
            return kwargs["on_done"]({"results": five_results[:4]}, 1.0)

        with patch("app.imagegen.backends.openai_material.submit_job", side_effect=fake_submit), \
             patch("app.imagegen.backends.openai_material.poll_job", side_effect=fake_poll_4), \
             patch("app.imagegen.backends.openai_material.download_result", side_effect=fake_download):
            check_raises("4 results raises GatewayOutputError", GatewayOutputError,
                         lambda: hub._generate("", "", {"image_bytes": colour_png}))

    print(f"\n{CHECKS - len(FAILURES)}/{CHECKS} checks passed")
    if FAILURES:
        print("FAILED: " + ", ".join(FAILURES))
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
