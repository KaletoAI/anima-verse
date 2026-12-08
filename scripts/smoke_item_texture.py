#!/usr/bin/env python3
"""Smoke: per-item 3D mesh embedded base-colour texture shrinking and metadata.

Usage:
    ./.venv/bin/python scripts/smoke_item_texture.py

Runs without the server: STORAGE_DIR and INSTANCE_DIR are pointed at a temp directory
before importing any app module or app.server. Never touches worlds/ or instance/.

Hand-derived expectations:
[a] A 2-triangle GLB built with glb_mesh.static_glb(positions, faces, uvs,
    image=<2048x1024 opaque RGB PNG>, mime="image/png"):
    - shrink_texture(glb, 1024) scales 2048x1024 -> 1024x512 (2048 -> 1024,
      round(1024 * 1024 / 2048) == 512), re-encodes as JPEG quality 90:
      info["texture_px"] == [1024, 512], info["texture_mime"] == "image/jpeg",
      info["texture_bytes"] == len(embedded JPEG);
    - base_body.base_color_image(out_glb) returns mime "image/jpeg" and decodes via
      PIL to size (1024, 512);
    - item_mesh.triangle_count(out_glb) == 2 (unchanged);
    - an RGBA PNG whose alpha channel is all 255 (2048x1024) also re-encodes to
      "image/jpeg" at [1024, 512].
[b] An RGBA PNG (2048x1024) with one transparent pixel (alpha == 0 at (0, 0)):
    - on the default OPAQUE material the renderer ignores alpha -> "image/jpeg";
    - the same texture in an EXT_texture_webp-only slot -> lossy WebP stored as given
      (replace_base_color keeps bytes whose mime equals the slot), 1024x512;
    - with alphaMode "BLEND", shrink_texture(glb, 1024) preserves alpha and encodes PNG (optimize=True):
      info["texture_px"] == [1024, 512], info["texture_mime"] == "image/png", and
      the decoded output image still has minimum alpha < 255.
[c] Already-small textures (max_px == 1024, no resize needed):
    - 512x512 JPEG -> shrink_texture returns input GLB bytes unchanged, with
      info == {"texture_px": [512, 512], "texture_mime": "image/jpeg",
      "texture_bytes": len(orig_jpg)};
    - 512x512 noisy opaque PNG -> JPEG is smaller than PNG, so it is re-encoded to
      "image/jpeg" at [512, 512];
    - 16x16 flat solid-colour opaque PNG -> PNG (~80 B) is smaller than JPEG (~600 B),
      so input GLB bytes are returned unchanged with "image/png".
[d] Generation, reduce, and post-step resilience:
    - When a delivered GLB is refused by base_body (two base-colour images, and also
      when base_body.replace_base_color raises ValueError), generation still publishes
      the original GLB (status == "done") and records meta["texture_error"];
    - Normal generation with texture_px == 1024 on the 2048x1024 PNG GLB publishes a
      shrunk [1024, 512] JPEG texture with meta["texture_px"] == 1024,
      meta["texture_size"] == [1024, 512], meta["texture_mime"] == "image/jpeg",
      meta["texture_bytes"] > 0, and no texture_error;
    - POST /inventory/items/{id}/mesh/reduce returns {"status": "unchanged", "tris": 2}
      when tris <= face_num * 1.05 and max(texture_size) <= texture_px (1024), queues
      and shrinks to [512, 256] (0 Blender calls) when texture_px == 512, returns HTTP
      400 on invalid texture_px (128), and mesh_meta backfills texture_size for older
      model.json files lacking texture_size.
"""
import io
import json
import logging
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILURES = []

TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def check(label, actual, expected):
    ok = actual == expected
    status = "OK  " if ok else "FAIL"
    print(f"  {status} {label}: {actual!r}" + ("" if ok else f" (expected {expected!r})"))
    if not ok:
        FAILURES.append(label)


def join_item_mesh_threads(timeout_s: float = 10.0) -> None:
    for th in list(threading.enumerate()):
        if th is not threading.current_thread() and th.name.startswith("item-mesh-"):
            th.join(timeout=timeout_s)


def make_quad_glb(glb_mesh_mod, image_bytes: bytes, mime: str) -> bytes:
    """Build a 2-triangle textured quad GLB via ``glb_mesh.static_glb``."""
    positions = np.array(
        [[0.0, 0.0, 0.0], [0.2, 0.0, 0.0], [0.2, 0.1, 0.05], [0.0, 0.1, 0.05]],
        dtype=np.float32,
    )
    faces = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64)
    uvs = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float32)
    return glb_mesh_mod.static_glb(positions, faces, uvs, image=image_bytes, mime=mime)


def with_material(glb_mesh_mod, model_validate_mod, glb: bytes, *, alpha_mode: str = "", webp: bool = False) -> bytes:
    """Rewrite the quad's JSON: set the material's ``alphaMode``, or turn its texture into an
    EXT_texture_webp-only slot (image mimeType image/webp, no core ``source``)."""
    parsed = model_validate_mod.parse_glb(glb)
    gltf = parsed["gltf"]
    if alpha_mode:
        gltf["materials"][0]["alphaMode"] = alpha_mode
    if webp:
        texture = gltf["textures"][0]
        if "source" in texture:  # static_glb may already write the WebP slot itself
            texture["extensions"] = {"EXT_texture_webp": {"source": texture.pop("source")}}
            gltf.setdefault("extensionsUsed", []).append("EXT_texture_webp")
        gltf["images"][0]["mimeType"] = "image/webp"
    return glb_mesh_mod.pack_glb(gltf, bytes(parsed["bin"]))


def make_two_texture_glb(glb_mesh_mod, model_validate_mod, base_glb: bytes, second_png: bytes) -> bytes:
    """Add a second material/texture/image so ``replace_base_color`` / ``base_color_image`` refuses it."""
    parsed = model_validate_mod.parse_glb(base_glb)
    gltf = parsed["gltf"]
    binary = bytearray(parsed["bin"])
    binary.extend(b"\x00" * (-len(binary) % 4))
    offset = len(binary)
    binary.extend(second_png)
    binary.extend(b"\x00" * (-len(binary) % 4))
    gltf["bufferViews"].append({"buffer": 0, "byteOffset": offset, "byteLength": len(second_png)})
    view_idx = len(gltf["bufferViews"]) - 1
    gltf["images"].append({"bufferView": view_idx, "mimeType": "image/png"})
    img_idx = len(gltf["images"]) - 1
    gltf["textures"].append({"source": img_idx})
    tex_idx = len(gltf["textures"]) - 1
    gltf["materials"].append(
        {"name": "Mat2", "pbrMetallicRoughness": {"baseColorTexture": {"index": tex_idx}}}
    )
    gltf["buffers"][0]["byteLength"] = len(binary)
    return glb_mesh_mod.pack_glb(gltf, bytes(binary))


def encode_image(arr: np.ndarray, fmt: str, **save_kwargs) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format=fmt, **save_kwargs)
    return buf.getvalue()


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="item-mesh-tex-") as tmp:
        os.environ["STORAGE_DIR"] = tmp
        os.environ["INSTANCE_DIR"] = tmp
        os.environ["ANIMATION_CLIPS_DIR"] = str(Path(tmp) / "clips")

        from app.core import paths
        paths.init(tmp)
        paths.init_instance(tmp)

        from app.core.db import init_schema
        init_schema()

        from app.blender import runner as blender_runner
        from app.core import auth_dependency, base_body, glb_mesh, item_mesh, model_validate
        from app.imagegen import service as imagegen_service
        from app.models.inventory import _get_item_dir, add_item, update_item

        rng = np.random.default_rng(42)

        # [a] 2048x1024 opaque RGB PNG -> [1024, 512] image/jpeg, tris unchanged
        print("[a] 2048x1024 opaque RGB PNG -> 1024x512 JPEG")
        xs = np.linspace(0, 255, 2048, dtype=np.uint8)[None, :]
        ys = np.linspace(0, 255, 1024, dtype=np.uint8)[:, None]
        rgb_2048x1024 = np.stack(
            [np.broadcast_to(xs, (1024, 2048)), np.broadcast_to(ys, (1024, 2048)), rng.integers(0, 256, (1024, 2048), dtype=np.uint8)],
            axis=-1,
        )
        png_2048x1024 = encode_image(rgb_2048x1024, "PNG")
        glb_rgb = make_quad_glb(glb_mesh, png_2048x1024, "image/png")
        check("[a] input triangle_count == 2", item_mesh.triangle_count(glb_rgb), 2)

        shrunk_glb, info_rgb = item_mesh.shrink_texture(glb_rgb, 1024)
        check("[a] info texture_px == [1024, 512]", info_rgb.get("texture_px"), [1024, 512])
        check("[a] info texture_mime == image/jpeg", info_rgb.get("texture_mime"), "image/jpeg")
        out_img_bytes, out_mime = base_body.base_color_image(shrunk_glb)
        check("[a] embedded mime == image/jpeg", out_mime, "image/jpeg")
        check("[a] info texture_bytes matches embedded bytes", info_rgb.get("texture_bytes"), len(out_img_bytes))
        with Image.open(io.BytesIO(out_img_bytes)) as dec_rgb:
            check("[a] decoded size == (1024, 512)", dec_rgb.size, (1024, 512))
            check("[a] decoded format == JPEG", dec_rgb.format, "JPEG")
        check("[a] output triangle_count unchanged == 2", item_mesh.triangle_count(shrunk_glb), 2)
        check("[a] shrunk GLB smaller than original PNG GLB", len(shrunk_glb) < len(glb_rgb), True)

        # Fully-opaque RGBA PNG (alpha == 255 everywhere) also encodes to JPEG
        rgba_opaque_arr = np.concatenate(
            [rgb_2048x1024, np.full((1024, 2048, 1), 255, dtype=np.uint8)], axis=-1
        )
        glb_rgba_opaque = make_quad_glb(glb_mesh, encode_image(rgba_opaque_arr, "PNG"), "image/png")
        _, info_rgba_opaque = item_mesh.shrink_texture(glb_rgba_opaque, 1024)
        check("[a] opaque RGBA -> image/jpeg", info_rgba_opaque.get("texture_mime"), "image/jpeg")
        check("[a] opaque RGBA -> [1024, 512]", info_rgba_opaque.get("texture_px"), [1024, 512])

        # [b] RGBA PNG with one transparent pixel -> image/png
        print("[b] RGBA PNG with one transparent pixel -> PNG preserved")
        rgba_trans_arr = rgba_opaque_arr.copy()
        rgba_trans_arr[0, 0, 3] = 0
        png_trans = encode_image(rgba_trans_arr, "PNG")
        # An OPAQUE material (the glTF default) ignores alpha -> JPEG even with a transparent pixel.
        shrunk_opq, info_opq = item_mesh.shrink_texture(make_quad_glb(glb_mesh, png_trans, "image/png"), 1024)
        check("[b] OPAQUE material drops alpha -> image/jpeg", info_opq.get("texture_mime"), "image/jpeg")
        # EXT_texture_webp slot -> lossy WebP stored as given (1024x512).
        glb_webp = with_material(glb_mesh, model_validate, make_quad_glb(glb_mesh, encode_image(rgb_2048x1024, "WEBP"), "image/webp"), webp=True)
        shrunk_webp, info_webp = item_mesh.shrink_texture(glb_webp, 1024)
        webp_bytes, webp_mime = base_body.base_color_image(shrunk_webp)
        check("[b] webp slot -> info image/webp", info_webp.get("texture_mime"), "image/webp")
        check("[b] webp slot stored as given", (webp_mime, len(webp_bytes)), ("image/webp", info_webp.get("texture_bytes")))
        with Image.open(io.BytesIO(webp_bytes)) as dec_webp:
            check("[b] webp decoded size == (1024, 512)", dec_webp.size, (1024, 512))
        glb_rgba_trans = with_material(glb_mesh, model_validate, make_quad_glb(glb_mesh, png_trans, "image/png"), alpha_mode="BLEND")
        shrunk_trans_glb, info_trans = item_mesh.shrink_texture(glb_rgba_trans, 1024)
        check("[b] info texture_px == [1024, 512]", info_trans.get("texture_px"), [1024, 512])
        check("[b] info texture_mime == image/png", info_trans.get("texture_mime"), "image/png")
        trans_bytes, trans_mime = base_body.base_color_image(shrunk_trans_glb)
        check("[b] embedded mime == image/png", trans_mime, "image/png")
        with Image.open(io.BytesIO(trans_bytes)) as dec_trans:
            check("[b] decoded size == (1024, 512)", dec_trans.size, (1024, 512))
            check("[b] decoded format == PNG", dec_trans.format, "PNG")
            alpha_min, _ = dec_trans.convert("RGBA").getchannel("A").getextrema()
            check("[b] transparency preserved (min alpha < 255)", alpha_min < 255, True)

        # [c] 512x512 JPEG with max_px 1024 -> bytes returned unchanged; small opaque PNG rule
        print("[c] 512x512 JPEG unchanged & small opaque PNG size comparison")
        noise_512 = rng.integers(0, 256, size=(512, 512, 3), dtype=np.uint8)
        jpg_512 = encode_image(noise_512, "JPEG", quality=85)
        glb_jpg_512 = make_quad_glb(glb_mesh, jpg_512, "image/jpeg")
        out_jpg_512, info_jpg_512 = item_mesh.shrink_texture(glb_jpg_512, 1024)
        check("[c] 512x512 JPEG GLB bytes unchanged", out_jpg_512 == glb_jpg_512, True)
        check("[c] 512x512 JPEG info texture_px", info_jpg_512.get("texture_px"), [512, 512])
        check("[c] 512x512 JPEG info texture_mime", info_jpg_512.get("texture_mime"), "image/jpeg")
        check("[c] 512x512 JPEG info texture_bytes", info_jpg_512.get("texture_bytes"), len(jpg_512))

        png_noisy_512 = encode_image(noise_512, "PNG")
        glb_noisy_png_512 = make_quad_glb(glb_mesh, png_noisy_512, "image/png")
        out_noisy_512, info_noisy_512 = item_mesh.shrink_texture(glb_noisy_png_512, 1024)
        check("[c] small noisy PNG re-encoded to JPEG", info_noisy_512.get("texture_mime"), "image/jpeg")
        check("[c] small noisy PNG JPEG smaller", info_noisy_512.get("texture_bytes", 0) < len(png_noisy_512), True)
        check("[c] small noisy PNG GLB smaller", len(out_noisy_512) < len(glb_noisy_png_512), True)

        solid_16 = np.full((16, 16, 3), 120, dtype=np.uint8)
        png_solid_16 = encode_image(solid_16, "PNG")
        glb_solid_16 = make_quad_glb(glb_mesh, png_solid_16, "image/png")
        out_solid_16, info_solid_16 = item_mesh.shrink_texture(glb_solid_16, 1024)
        check("[c] tiny flat PNG kept unchanged when JPEG is larger", out_solid_16 == glb_solid_16, True)
        check("[c] tiny flat PNG keeps image/png", info_solid_16.get("texture_mime"), "image/png")

        # [d] Generation, reduce, backfill, and texture_error resilience
        print("[d] Generation, reduce, backfill, and texture_error resilience")
        glb_two_tex = make_two_texture_glb(glb_mesh, model_validate, glb_rgb, png_solid_16)

        lod_calls = []
        state = {"deliver_bytes": glb_rgb}

        class FakeImageService:
            pool = None

            def generate_mesh(self, source_image_path, output_path, **kwargs):
                Path(output_path).write_bytes(state["deliver_bytes"])
                return {"ok": True, "path": output_path, "backend": "fake-mesh", "routing": {"chain": ["fake-mesh"]}}

        def fake_runner_run(script, *, inputs=None, params=None, out_dir=None, timeout_s=0):
            lod_calls.append({"script": script, "params": dict(params or {})})
            raise AssertionError("Blender LOD should not be called for 2-triangle meshes")

        logging.disable(logging.INFO)
        from app.server import app as server_app
        from fastapi.testclient import TestClient

        def session_user(request):
            if request.headers.get("x-test-user") == "admin":
                return {"id": "u_admin", "username": "admin", "role": "admin", "allowed_characters": []}
            return None

        def make_imaged_item(name: str) -> str:
            it = add_item(name=name, description=f"Item {name}")
            iid = it["id"]
            idir = _get_item_dir(iid, create=True)
            (idir / "image.png").write_bytes(TINY_PNG)
            update_item(iid, {"image": "image.png"})
            return iid

        item_refuse_2tex = make_imaged_item("Two-Material Shield")
        item_refuse_patch = make_imaged_item("Meshopt Reliquary")
        item_ok = make_imaged_item("Painted Vase")
        admin_h = {"x-test-user": "admin"}

        with (
            patch.object(auth_dependency, "_get_session_user", side_effect=session_user),
            patch.object(imagegen_service, "get_image_service", return_value=FakeImageService()),
            patch.object(blender_runner, "run", side_effect=fake_runner_run),
        ):
            client = TestClient(server_app)

            # (d1) Two base-colour images -> refused by base_body, still published with texture_error
            state["deliver_bytes"] = glb_two_tex
            r_2tex = client.post(
                f"/inventory/items/{item_refuse_2tex}/mesh/generate",
                json={"face_num": 20000, "texture_px": 1024},
                headers=admin_h,
            )
            join_item_mesh_threads()
            check("[d] 2-tex generate HTTP 200", r_2tex.status_code, 200)
            meta_2tex = item_mesh.mesh_meta(item_refuse_2tex) or {}
            check("[d] 2-tex status == done", meta_2tex.get("status"), "done")
            check("[d] 2-tex texture_error recorded", bool(meta_2tex.get("texture_error")), True)
            glb_2tex_path, _ = item_mesh.mesh_paths(item_refuse_2tex)
            check("[d] 2-tex original GLB published", glb_2tex_path.read_bytes() == glb_two_tex, True)

            # (d2) replace_base_color raising ValueError -> still published with texture_error
            state["deliver_bytes"] = glb_rgb
            with patch.object(base_body, "replace_base_color", side_effect=ValueError("unsafe meshopt view")):
                r_patch = client.post(
                    f"/inventory/items/{item_refuse_patch}/mesh/generate",
                    json={"face_num": 20000, "texture_px": 1024},
                    headers=admin_h,
                )
                join_item_mesh_threads()
            check("[d] monkeypatched generate HTTP 200", r_patch.status_code, 200)
            meta_patch = item_mesh.mesh_meta(item_refuse_patch) or {}
            check("[d] monkeypatched status == done", meta_patch.get("status"), "done")
            check("[d] monkeypatched texture_error", meta_patch.get("texture_error"), "unsafe meshopt view")
            glb_patch_path, _ = item_mesh.mesh_paths(item_refuse_patch)
            check("[d] monkeypatched original GLB published", glb_patch_path.read_bytes() == glb_rgb, True)

            # (d3) Normal generation shrinks 2048x1024 PNG -> 1024x512 JPEG
            state["deliver_bytes"] = glb_rgb
            r_ok = client.post(
                f"/inventory/items/{item_ok}/mesh/generate",
                json={"face_num": 20000, "texture_px": 1024},
                headers=admin_h,
            )
            join_item_mesh_threads()
            check("[d] normal generate HTTP 200", r_ok.status_code, 200)
            meta_ok = item_mesh.mesh_meta(item_ok) or {}
            check("[d] normal status == done", meta_ok.get("status"), "done")
            check("[d] meta texture_px == 1024", meta_ok.get("texture_px"), 1024)
            check("[d] meta texture_size == [1024, 512]", meta_ok.get("texture_size"), [1024, 512])
            check("[d] meta texture_mime == image/jpeg", meta_ok.get("texture_mime"), "image/jpeg")
            check("[d] meta texture_bytes > 0", int(meta_ok.get("texture_bytes") or 0) > 0, True)
            check("[d] no texture_error on normal generate", "texture_error" in meta_ok, False)

            # (d4) Invalid texture_px -> HTTP 400 on both generate and reduce
            r_bad_gen = client.post(
                f"/inventory/items/{item_ok}/mesh/generate",
                json={"face_num": 20000, "texture_px": 128},
                headers=admin_h,
            )
            check("[d] invalid texture_px on generate -> 400", r_bad_gen.status_code, 400)
            r_bad_red = client.post(
                f"/inventory/items/{item_ok}/mesh/reduce",
                json={"face_num": 20000, "texture_px": 128},
                headers=admin_h,
            )
            check("[d] invalid texture_px on reduce -> 400", r_bad_red.status_code, 400)

            # (d5) Reduce when tris <= face_num*1.05 AND texture <= 1024 -> unchanged
            r_unch = client.post(
                f"/inventory/items/{item_ok}/mesh/reduce",
                json={"face_num": 20000, "texture_px": 1024},
                headers=admin_h,
            )
            check("[d] reduce at 1024 -> unchanged", r_unch.json(), {"status": "unchanged", "tris": 2})

            # (d6) Reduce with texture_px == 512 shrinks texture without calling Blender LOD
            r_red_512 = client.post(
                f"/inventory/items/{item_ok}/mesh/reduce",
                json={"face_num": 20000, "texture_px": 512},
                headers=admin_h,
            )
            join_item_mesh_threads()
            check("[d] texture-only reduce queued", r_red_512.json(), {"status": "queued"})
            check("[d] 0 Blender calls for texture-only reduce", len(lod_calls), 0)
            meta_512 = item_mesh.mesh_meta(item_ok) or {}
            check("[d] reduced texture_px == 512", meta_512.get("texture_px"), 512)
            check("[d] reduced texture_size == [512, 256]", meta_512.get("texture_size"), [512, 256])
            check("[d] reduced reduce_passes == 0", meta_512.get("reduce_passes"), 0)

            # (d7) mesh_meta backfills texture_size for older model.json without texture_size
            _, meta_ok_path = item_mesh.mesh_paths(item_ok)
            legacy_meta = json.loads(meta_ok_path.read_text(encoding="utf-8"))
            legacy_meta.pop("texture_size", None)
            meta_ok_path.write_text(json.dumps(legacy_meta), encoding="utf-8")
            backfilled = item_mesh.mesh_meta(item_ok) or {}
            check("[d] mesh_meta backfills texture_size", backfilled.get("texture_size"), [512, 256])

    if FAILURES:
        print(f"\nFAIL: {len(FAILURES)} check(s) failed: {FAILURES}")
        return 1
    print("\nALL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
