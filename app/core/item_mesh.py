"""Per-item 3D mesh storage, generation, copying and deletion.

World-placeable items store a single unrigged GLB and its JSON metadata
sidecar (``model.glb`` + ``model.json``) inside the item's own media
directory (or the shared item directory for shared-library items).
Generation runs in a background daemon thread through the ``mesh_item``
occasion on ``get_image_service().generate_mesh(...)``.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from app.core import glb_mesh, http_files, variant_base, write_gate
from app.core.keyed_lock import keyed_lock
from app.core.log import get_logger
from app.core.timeutils import utc_now_iso
from app.models.inventory import (
    _get_item_dir,
    _get_shared_item_dir,
    get_item,
    get_item_image_path,
)

logger = get_logger("item_mesh")

MESH_OCCASION = "mesh_item"
MODEL_FILENAME = "model.glb"
META_FILENAME = "model.json"

DEFAULT_FACE_NUM = 20000
MIN_FACE_NUM = 500
MAX_FACE_NUM = 200000
REDUCE_TOLERANCE = 1.05
MAX_REDUCE_PASSES = 3

DEFAULT_TEXTURE_PX = 1024
MIN_TEXTURE_PX = 256
MAX_TEXTURE_PX = 4096

def _normalize_int_range(raw: Any, *, name: str, default: int, lo: int, hi: int) -> int:
    msg = f"{name} must be an integer between {lo} and {hi}"
    if raw is None:
        return default
    if isinstance(raw, bool):
        raise ValueError(msg)
    if isinstance(raw, int):
        val = raw
    elif isinstance(raw, float):
        if not math.isfinite(raw) or not raw.is_integer():
            raise ValueError(msg)
        val = int(raw)
    elif isinstance(raw, str):
        s = raw.strip()
        if not s:
            raise ValueError(msg)
        try:
            val = int(s, 10)
        except ValueError as exc:
            raise ValueError(msg) from exc
    else:
        raise ValueError(msg)
    if val < lo or val > hi:
        raise ValueError(msg)
    return val


def normalize_face_num(raw: Any) -> int:
    """Validate and normalize ``face_num`` into ``[MIN_FACE_NUM, MAX_FACE_NUM]``."""
    return _normalize_int_range(
        raw, name="face_num", default=DEFAULT_FACE_NUM, lo=MIN_FACE_NUM, hi=MAX_FACE_NUM
    )


def normalize_texture_px(raw: Any) -> int:
    """Validate and normalize ``texture_px`` into ``[MIN_TEXTURE_PX, MAX_TEXTURE_PX]``."""
    return _normalize_int_range(
        raw, name="texture_px", default=DEFAULT_TEXTURE_PX, lo=MIN_TEXTURE_PX, hi=MAX_TEXTURE_PX
    )


def shrink_texture(glb_bytes: bytes, max_px: int) -> Tuple[bytes, Dict[str, Any]]:
    """Shrink and compactly re-encode the embedded base-colour texture of ``glb_bytes``."""
    from PIL import Image
    from app.core import base_body
    if max_px < 1:
        raise ValueError("max_px must be positive")
    orig_bytes, orig_mime = base_body.base_color_image(glb_bytes)
    # The renderer reads alpha only when a material asks for it; an OPAQUE
    # material (the glTF default) ignores the channel, so it may be dropped.
    from app.core.model_validate import parse_glb
    gltf = parse_glb(glb_bytes)["gltf"]
    materials = gltf.get("materials") or []
    alpha_used = any((m or {}).get("alphaMode", "OPAQUE") != "OPAQUE" for m in materials)
    webp_slot = any("EXT_texture_webp" in ((t or {}).get("extensions") or {}) for t in gltf.get("textures") or [])
    with Image.open(io.BytesIO(orig_bytes)) as src_im:
        src_im.load()
        orig_format = (src_im.format or "").upper()
        w, h = src_im.size
        has_non_opaque_alpha = False
        if alpha_used and (
            "A" in src_im.getbands()
            or "a" in src_im.getbands()
            or (src_im.mode == "P" and "transparency" in src_im.info)
        ):
            rgba = src_im.convert("RGBA")
            alpha_min, _ = rgba.getchannel("A").getextrema()
            has_non_opaque_alpha = alpha_min < 255
            work: Image.Image = rgba if has_non_opaque_alpha else rgba.convert("RGB")
        else:
            work = src_im.convert("RGB")

    needs_resize = max(w, h) > max_px
    is_jpeg = orig_mime.lower() in ("image/jpeg", "image/jpg") or orig_format == "JPEG"
    if not needs_resize and is_jpeg:
        return glb_bytes, {
            "texture_px": [int(w), int(h)],
            "texture_mime": "image/jpeg",
            "texture_bytes": len(orig_bytes),
        }

    if needs_resize:
        if w >= h:
            new_w = int(max_px)
            new_h = max(1, round(h * max_px / w))
        else:
            new_h = int(max_px)
            new_w = max(1, round(w * max_px / h))
        work = work.resize((new_w, new_h), Image.Resampling.LANCZOS)
        w, h = new_w, new_h

    buf = io.BytesIO()
    if webp_slot:
        # An EXT_texture_webp slot takes WebP bytes as given; any other format
        # would be re-encoded there as LOSSLESS WebP and grow the file.
        out_mime = "image/webp"
        work.save(buf, format="WEBP", quality=88, method=4)
    elif has_non_opaque_alpha:
        out_mime = "image/png"
        work.save(buf, format="PNG", optimize=True)
    else:
        out_mime = "image/jpeg"
        if work.mode != "RGB":
            work = work.convert("RGB")
        work.save(buf, format="JPEG", quality=90)
    encoded = buf.getvalue()

    if not needs_resize and len(encoded) >= len(orig_bytes):
        return glb_bytes, {
            "texture_px": [int(w), int(h)],
            "texture_mime": orig_mime or ("image/png" if orig_format == "PNG" else out_mime),
            "texture_bytes": len(orig_bytes),
        }

    out_glb = base_body.replace_base_color(glb_bytes, encoded, out_mime)
    return out_glb, {
        "texture_px": [int(w), int(h)],
        "texture_mime": out_mime,
        "texture_bytes": len(encoded),
    }


def _read_texture_size(glb_bytes: bytes) -> Optional[list[int]]:
    """Return ``[width, height]`` of the embedded base-colour image when readable, else ``None``."""
    from PIL import Image
    from app.core import base_body
    with contextlib.suppress(Exception):
        img_bytes, _mime = base_body.base_color_image(glb_bytes)
        with Image.open(io.BytesIO(img_bytes)) as im:
            w, h = im.size
            if w > 0 and h > 0:
                return [int(w), int(h)]
    return None


def _has_embedded_images(glb_bytes: bytes) -> bool:
    """Return ``True`` when ``glb_bytes`` declares at least one image (or cannot be inspected)."""
    from app.core.model_validate import parse_glb
    try:
        return bool(parse_glb(glb_bytes).get("images"))
    except Exception:  # noqa: BLE001
        return True


def _texture_needs_shrink(glb_bytes: bytes, target_px: int) -> bool:
    """Return ``True`` when the embedded base-colour texture exceeds ``target_px`` or cannot be read."""
    from PIL import Image
    from app.core import base_body
    try:
        img_bytes, _mime = base_body.base_color_image(glb_bytes)
        with Image.open(io.BytesIO(img_bytes)) as im:
            w, h = im.size
        return max(int(w), int(h)) > target_px
    except ValueError as exc:
        if str(exc) == "Expected exactly one base-colour image, found 0":
            return False
        return True
    except Exception:  # noqa: BLE001
        return True


def triangle_count(glb_bytes: bytes) -> int:
    """Return the triangle count of ``glb_bytes`` via ``glb_mesh.static_arrays``."""
    return int(len(glb_mesh.static_arrays(glb_bytes)[1]))


def _reduce_glb(src: Path, face_num: int, tris: int, out_dir: Path) -> Tuple[Path, int]:
    """Reduce ``src`` toward ``face_num`` triangles via Blender's ``lod`` script."""
    from app.blender import runner
    from app.blender.refine import unavailable_reason

    ratio = face_num / tris
    res = runner.run(
        "lod",
        inputs={"model": Path(src)},
        params={"ratios": [ratio], "merge_vertices": True},
        out_dir=Path(out_dir),
        timeout_s=600,
    )
    outputs = (res or {}).get("outputs") if isinstance(res, dict) else None
    if not isinstance(res, dict) or not res.get("ok") or not outputs:
        err = (
            (res.get("error") if isinstance(res, dict) else None)
            or unavailable_reason()
            or "no stage produced"
        )
        raise RuntimeError(str(err))
    out_path = Path(next(iter(outputs.values())))
    if not out_path.is_file():
        raise RuntimeError(unavailable_reason() or "reduced mesh output missing")
    stages = (res.get("data") or {}).get("stages") or []
    stage_tris = stages[0].get("tris") if stages and isinstance(stages[0], dict) else None
    achieved = int(stage_tris) if stage_tris is not None else triangle_count(out_path.read_bytes())
    return out_path, achieved


def _reduce_to_target(
    src_path: Path, face_num: int, tris: int, out_dir: Path
) -> Tuple[Path, int, int]:
    """Repeat ``_reduce_glb`` up to ``MAX_REDUCE_PASSES`` passes until within tolerance or stalled."""
    current_path = Path(src_path)
    current_tris = int(tris)
    passes = 0
    while current_tris > face_num * REDUCE_TOLERANCE and passes < MAX_REDUCE_PASSES:
        passes += 1
        pass_dir = Path(out_dir) / f"pass_{passes}"
        pass_dir.mkdir(parents=True, exist_ok=True)
        prev_tris = current_tris
        current_path, current_tris = _reduce_glb(current_path, face_num, prev_tris, pass_dir)
        if current_tris >= 0.98 * prev_tris:
            break
    return current_path, current_tris, passes


def _item_media_dir(item_id: str, *, create: bool = False) -> Path:
    """Return the item's media directory (shared for shared items); never create on read."""
    item = get_item(item_id)
    if item and item.get("_shared"):
        return _get_shared_item_dir(item_id, create=create)
    return _get_item_dir(item_id, create=create)


def mesh_paths(item_id: str) -> Tuple[Path, Path]:
    """Return ``(model.glb, model.json)`` for ``item_id`` without creating directories."""
    item_dir = _item_media_dir(item_id, create=False)
    return item_dir / MODEL_FILENAME, item_dir / META_FILENAME


def _read_meta(meta_path: Path) -> Dict[str, Any]:
    if not meta_path.is_file():
        return {}
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_meta(meta_path: Path, data: Dict[str, Any]) -> None:
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    with http_files.sibling_stage(meta_path) as stage:
        stage.write_bytes(payload)
        http_files.atomic_replace(stage, meta_path)


def mesh_meta(item_id: str) -> Optional[Dict[str, Any]]:
    """Return parsed ``model.json`` plus ``version`` when ``model.glb`` exists, or ``None``.

    While a generation is running before any GLB exists, returns the JSON with
    ``status == "running"`` and no ``version`` key.
    """
    glb_path, meta_path = mesh_paths(item_id)
    has_glb = glb_path.is_file()
    has_meta = meta_path.is_file()
    if not has_glb and not has_meta:
        return None
    meta = _read_meta(meta_path) if has_meta else {}
    meta.pop("version", None)
    if has_glb:
        meta["version"] = http_files.content_version(glb_path)
        need_tris = "tris" not in meta
        need_tex = "texture_size" not in meta
        if need_tris or need_tex:
            raw_glb: Optional[bytes] = None
            with contextlib.suppress(Exception):
                raw_glb = glb_path.read_bytes()
            if raw_glb is not None:
                if need_tris:
                    with contextlib.suppress(Exception):
                        meta["tris"] = triangle_count(raw_glb)
                if need_tex:
                    tex_size = _read_texture_size(raw_glb)
                    if tex_size is not None:
                        meta["texture_size"] = tex_size
    return meta


def _compute_bbox(glb_bytes: bytes) -> list[float]:
    """Parse ``glb_bytes`` via ``glb_mesh.static_arrays`` and return ``[minx, miny, minz, maxx, maxy, maxz]``."""
    positions = glb_mesh.static_arrays(glb_bytes)[0]
    if len(positions) == 0:
        raise ValueError("The delivered GLB contains no vertices")
    lo = positions.min(axis=0)
    hi = positions.max(axis=0)
    return [
        round(float(lo[0]), 6),
        round(float(lo[1]), 6),
        round(float(lo[2]), 6),
        round(float(hi[0]), 6),
        round(float(hi[1]), 6),
        round(float(hi[2]), 6),
    ]


class MeshReplaced(RuntimeError):
    """The mesh a job worked on is no longer the item's mesh, or the item is gone. The job's result is dropped."""


def _check_still(item_id: str, glb_path: Path, served: str) -> None:
    """Inside the write gate: MeshReplaced unless the item still has the ``model.glb`` whose fingerprint is
    ``served`` ("" = none). A record this process left at ``running`` is settled then."""
    if get_item(item_id) and write_gate.fingerprint(glb_path) == served:
        return
    meta_path = glb_path.with_name(META_FILENAME)
    meta = _read_meta(meta_path)
    if meta.get("status") == "running":
        record = {k: v for k, v in meta.items() if k != "started_at"}
        _write_meta(meta_path, {**record, "status": "done" if glb_path.is_file() else "none"})
    raise MeshReplaced("the item or its mesh was replaced during the job")


def _record_failure(item_id: str, served: str, error: str) -> None:
    """The job failed: ``failed`` and the reason join the facts of the previous mesh, unless that was replaced."""
    glb_path, meta_path = mesh_paths(item_id)
    with write_gate.writing():
        try:
            _check_still(item_id, glb_path, served)
        except MeshReplaced as e:
            logger.info("Item mesh %s: failure not recorded — %s", item_id, e)
            return
        prior = {k: v for k, v in _read_meta(meta_path).items() if k not in ("status", "error", "started_at")}
        _write_meta(meta_path, {**prior, "status": "failed", "error": error})


def _generate_worker(
    item_id: str,
    image_path: str,
    face_num: int = DEFAULT_FACE_NUM,
    texture_px: int = DEFAULT_TEXTURE_PX,
    backend: str = "",
) -> None:
    """Background worker: run ``mesh_item`` generation, validate GLB and atomically publish."""
    from app.core.task_queue import get_task_queue
    from app.imagegen.service import get_image_service

    item = get_item(item_id)
    name = str((item or {}).get("name") or item_id)
    task_id = ""
    try:
        task_id = get_task_queue().track_start(
            "model3d_generation",
            f"Item mesh: {name}",
            agent_name=name,
            start_running=True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Item mesh %s: track_start failed: %s", item_id, exc)
        task_id = ""

    track_error = ""
    try:
        with keyed_lock("item_mesh", item_id):
            glb_path, meta_path = mesh_paths(item_id)
            glb_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_glb = glb_path.parent / f".model.{uuid.uuid4().hex[:8]}.glb"
            served = write_gate.fingerprint(glb_path)
            try:
                source_bytes = Path(image_path).read_bytes()
                source_sha = hashlib.sha256(source_bytes).hexdigest()

                res = get_image_service().generate_mesh(
                    source_image_path=str(image_path),
                    output_path=str(tmp_glb),
                    backend_glob=backend,
                    occasion=MESH_OCCASION,
                    mesh_name=f"item-{item_id}",
                    face_num=face_num,
                    texture_size=texture_px,
                )
                if not isinstance(res, dict) or not res.get("ok"):
                    err = (res or {}).get("error") if isinstance(res, dict) else None
                    raise RuntimeError(str(err or "mesh generation failed"))

                delivered = Path(str(res.get("path") or ""))
                if not delivered.is_file():
                    raise RuntimeError("mesh generation delivered no file")

                glb_bytes = delivered.read_bytes()
                tris_delivered = triangle_count(glb_bytes)
                tris = tris_delivered
                reduce_passes = 0
                reduce_error: Optional[str] = None
                bytes_changed = False

                if tris_delivered > face_num * REDUCE_TOLERANCE:
                    try:
                        with tempfile.TemporaryDirectory(prefix="av-item-lod-") as lod_tmp:
                            reduced_path, reduced_tris, reduce_passes = _reduce_to_target(
                                delivered, face_num, tris_delivered, Path(lod_tmp)
                            )
                            reduced_bytes = reduced_path.read_bytes()
                            bbox = _compute_bbox(reduced_bytes)
                            glb_bytes = reduced_bytes
                            tris = reduced_tris
                            bytes_changed = True
                    except Exception as red_exc:  # noqa: BLE001 — post-steps never discard the delivered mesh
                        reduce_error = (str(red_exc) or type(red_exc).__name__)[:300]
                        logger.warning(
                            "Item mesh %s reduction failed, keeping delivered mesh: %s",
                            item_id,
                            reduce_error,
                        )
                        bbox = _compute_bbox(glb_bytes)
                else:
                    bbox = _compute_bbox(glb_bytes)

                tex_info: Optional[Dict[str, Any]] = None
                texture_error: Optional[str] = None
                if _has_embedded_images(glb_bytes):
                    try:
                        shrunk_bytes, tex_info = shrink_texture(glb_bytes, texture_px)
                        if shrunk_bytes is not glb_bytes and shrunk_bytes != glb_bytes:
                            glb_bytes = shrunk_bytes
                            bytes_changed = True
                    except Exception as tex_exc:  # noqa: BLE001 — post-steps never discard the delivered mesh
                        texture_error = (str(tex_exc) or type(tex_exc).__name__)[:300]
                        logger.warning(
                            "Item mesh %s texture shrink failed, keeping original texture: %s",
                            item_id,
                            texture_error,
                        )

                with write_gate.writing():
                    _check_still(item_id, glb_path, served)
                    glb_path.parent.mkdir(parents=True, exist_ok=True)
                    if (not bytes_changed and delivered.is_file()
                            and delivered.parent.resolve() == glb_path.parent.resolve()):
                        http_files.atomic_replace(delivered, glb_path)
                    else:
                        tmp_glb.write_bytes(glb_bytes)
                        http_files.atomic_replace(tmp_glb, glb_path)
                        if delivered != tmp_glb and delivered.parent.resolve() == glb_path.parent.resolve():
                            delivered.unlink(missing_ok=True)

                    record: Dict[str, Any] = {
                        "status": "done",
                        "created_at": utc_now_iso(),
                        "source_sha": source_sha,
                        "backend": str(res.get("backend") or ""),
                        "routing": res.get("routing") or {},
                        "bbox": bbox,
                        "face_num": face_num,
                        "tris": tris,
                        "tris_delivered": tris_delivered,
                        "reduce_passes": reduce_passes,
                        "texture_px": texture_px,
                    }
                    if tex_info is not None:
                        record["texture_size"] = tex_info["texture_px"]
                        record["texture_mime"] = tex_info["texture_mime"]
                        record["texture_bytes"] = tex_info["texture_bytes"]
                    else:
                        fallback_tex_size = _read_texture_size(glb_bytes)
                        if fallback_tex_size is not None:
                            record["texture_size"] = fallback_tex_size
                    if res.get("fallback_from"):
                        record["fallback_from"] = res["fallback_from"]
                    if reduce_error:
                        record["reduce_error"] = reduce_error
                    if texture_error:
                        record["texture_error"] = texture_error
                    _write_meta(meta_path, record)
                logger.info("Item mesh %s generated via %s", item_id, record["backend"])
            except MeshReplaced as e:
                track_error = str(e)
                logger.info("Item mesh %s: result dropped — %s", item_id, e)
            except Exception as e:  # noqa: BLE001 — recorded in model.json; any previous model.glb stays
                err = (str(e) or type(e).__name__)[:300]
                track_error = err
                logger.warning("Item mesh %s failed: %s", item_id, err)
                # A failed job leaves the previous model.glb in place, so its record
                # facts stay too; only the status and the error are new.
                _record_failure(item_id, served, err)
            finally:
                tmp_glb.unlink(missing_ok=True)
    except BaseException as exc:
        if not track_error:
            track_error = (str(exc) or type(exc).__name__)[:300]
        raise
    finally:
        if task_id:
            try:
                get_task_queue().track_finish(task_id, error=track_error)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Item mesh %s: track_finish failed: %s", item_id, exc)


class MeshRunning(RuntimeError):
    """A mesh of this item is being made already."""


_START_LOCK = threading.Lock()


def start_generate(
    item_id: str,
    face_num: Any = None,
    texture_px: Any = None,
    backend: str = "", *,
    once: bool = False,
) -> Dict[str, Any]:
    """Queue 3D mesh generation for ``item_id`` in a background daemon thread.

    Raises:
        LookupError: when ``item_id`` does not exist.
        ValueError: when ``face_num`` / ``texture_px`` is invalid or the item has no image yet.
        MediaGenerationDisabled: when media generation is switched off.
        MeshRunning: with ``once``, while a mesh of this item is being made.
    """
    target_faces = normalize_face_num(face_num)
    target_texture_px = normalize_texture_px(texture_px)
    target_backend = str(backend or "").strip()

    item = get_item(item_id)
    if not item:
        raise LookupError(f"Item not found: {item_id}")

    image_path = get_item_image_path(item_id)
    if not image_path:
        raise ValueError("Generate the item image first")

    from app.imagegen.base import MediaGenerationDisabled, media_generation_enabled
    if not media_generation_enabled():
        raise MediaGenerationDisabled("Media generation is disabled for this world")

    _glb_path, meta_path = mesh_paths(item_id)
    # Keep the previous record's facts (bbox, source) while a new job runs: the
    # model.glb they describe is still the one served until the job publishes.
    with write_gate.writing(), _START_LOCK:
        before = _read_meta(meta_path)
        if once and before.get("status") == "running":
            from app.core.task_queue import BEING_MADE
            raise MeshRunning(BEING_MADE)
        prior = {
            k: v
            for k, v in before.items()
            if k not in ("status", "error", "auto_error", "auto_failed_at", "step")
        }
        _write_meta(meta_path, {**prior, "status": "running", "started_at": utc_now_iso()})

    threading.Thread(
        target=_generate_worker,
        args=(item_id, image_path, target_faces, target_texture_px, target_backend),
        daemon=True,
        name=f"item-mesh-{item_id[:8]}",
    ).start()
    return {"status": "queued"}


def _reduce_worker(item_id: str, face_num: int, texture_px: int = DEFAULT_TEXTURE_PX) -> None:
    """Background worker: reduce an existing item mesh and shrink its texture, then publish."""
    from app.core.task_queue import get_task_queue

    item = get_item(item_id)
    name = str((item or {}).get("name") or item_id)
    task_id = ""
    try:
        task_id = get_task_queue().track_start(
            "model3d_generation",
            f"Item mesh reduce: {name}",
            agent_name=name,
            start_running=True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Item mesh %s: track_start failed: %s", item_id, exc)
        task_id = ""

    track_error = ""
    try:
        with keyed_lock("item_mesh", item_id):
            glb_path, meta_path = mesh_paths(item_id)
            served = ""
            try:
                if not glb_path.is_file():
                    raise RuntimeError("Item mesh not found")
                old_bytes = glb_path.read_bytes()
                served = hashlib.sha256(old_bytes).hexdigest()
                old_tris = triangle_count(old_bytes)
                new_bytes = old_bytes
                new_tris = old_tris
                reduce_passes = 0
                did_face_reduce = False

                if old_tris > face_num * REDUCE_TOLERANCE:
                    with tempfile.TemporaryDirectory(prefix="av-item-lod-") as lod_tmp:
                        reduced_path, new_tris, reduce_passes = _reduce_to_target(
                            glb_path, face_num, old_tris, Path(lod_tmp)
                        )
                        new_bytes = reduced_path.read_bytes()
                    did_face_reduce = True

                tex_info: Optional[Dict[str, Any]] = None
                texture_error: Optional[str] = None
                if _has_embedded_images(new_bytes):
                    try:
                        new_bytes, tex_info = shrink_texture(new_bytes, texture_px)
                    except Exception as tex_exc:  # noqa: BLE001 — post-steps never discard the mesh
                        texture_error = (str(tex_exc) or type(tex_exc).__name__)[:300]
                        logger.warning(
                            "Item mesh %s texture shrink failed during reduce, keeping original texture: %s",
                            item_id,
                            texture_error,
                        )

                bbox = _compute_bbox(new_bytes)
                with write_gate.writing():
                    _check_still(item_id, glb_path, served)
                    with http_files.sibling_stage(glb_path) as stage:
                        stage.write_bytes(new_bytes)
                        http_files.atomic_replace(stage, glb_path)

                    prior = {
                        k: v
                        for k, v in _read_meta(meta_path).items()
                        if k
                        not in (
                            "status",
                            "error",
                            "started_at",
                            "reduce_error",
                            "texture_error",
                            "texture_size",
                            "texture_mime",
                            "texture_bytes",
                            "version",
                        )
                    }
                    record: Dict[str, Any] = {
                        **prior,
                        "status": "done",
                        "face_num": face_num,
                        "tris": new_tris,
                        "reduce_passes": reduce_passes,
                        "texture_px": texture_px,
                        "bbox": bbox,
                    }
                    if did_face_reduce:
                        record["reduced_from"] = old_tris
                    if tex_info is not None:
                        record["texture_size"] = tex_info["texture_px"]
                        record["texture_mime"] = tex_info["texture_mime"]
                        record["texture_bytes"] = tex_info["texture_bytes"]
                    else:
                        fallback_tex_size = _read_texture_size(new_bytes)
                        if fallback_tex_size is not None:
                            record["texture_size"] = fallback_tex_size
                    if texture_error:
                        record["texture_error"] = texture_error
                    if "created_at" not in record:
                        record["created_at"] = utc_now_iso()
                    _write_meta(meta_path, record)
                logger.info("Item mesh %s reduced (%d -> %d tris)", item_id, old_tris, new_tris)
            except MeshReplaced as e:
                track_error = str(e)
                logger.info("Item mesh %s: reduction dropped — %s", item_id, e)
            except Exception as e:  # noqa: BLE001 — leaves old model.glb untouched
                err = (str(e) or type(e).__name__)[:300]
                track_error = err
                logger.warning("Item mesh %s reduce failed: %s", item_id, err)
                _record_failure(item_id, served, err)
    except BaseException as exc:
        if not track_error:
            track_error = (str(exc) or type(exc).__name__)[:300]
        raise
    finally:
        if task_id:
            try:
                get_task_queue().track_finish(task_id, error=track_error)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Item mesh %s: track_finish failed: %s", item_id, exc)


def start_reduce(item_id: str, face_num: Any = None, texture_px: Any = None) -> Dict[str, Any]:
    """Queue Blender LOD reduction and/or texture shrink of an existing item mesh."""
    target_faces = normalize_face_num(face_num)
    target_texture_px = normalize_texture_px(texture_px)

    if not get_item(item_id):
        raise LookupError(f"Item not found: {item_id}")
    glb_path, meta_path = mesh_paths(item_id)
    if not glb_path.is_file():
        raise LookupError(f"Item mesh not found: {item_id}")

    raw_glb = glb_path.read_bytes()
    current_tris = triangle_count(raw_glb)
    if current_tris <= target_faces * REDUCE_TOLERANCE and not _texture_needs_shrink(
        raw_glb, target_texture_px
    ):
        return {"status": "unchanged", "tris": current_tris}

    with write_gate.writing():
        prior = {k: v for k, v in _read_meta(meta_path).items() if k not in ("status", "error")}
        _write_meta(meta_path, {**prior, "status": "running", "started_at": utc_now_iso()})

    threading.Thread(
        target=_reduce_worker,
        args=(item_id, target_faces, target_texture_px),
        daemon=True,
        name=f"item-mesh-reduce-{item_id[:8]}",
    ).start()
    return {"status": "queued"}


def copy_from(item_id: str, source_item_id: str) -> Dict[str, Any]:
    """Copy ``model.glb`` and ``model.json`` (with ``copied_from``) from ``source_item_id`` to ``item_id``."""
    if not get_item(item_id):
        raise LookupError(f"Item not found: {item_id}")
    if not get_item(source_item_id):
        raise LookupError(f"Source item not found: {source_item_id}")

    src_glb, src_meta_path = mesh_paths(source_item_id)
    dst_glb, dst_meta_path = mesh_paths(item_id)

    lock_keys = sorted({item_id, source_item_id})
    with contextlib.ExitStack() as stack:
        for key in lock_keys:
            stack.enter_context(keyed_lock("item_mesh", key))
        if not src_glb.is_file():
            raise LookupError(f"Source item has no mesh: {source_item_id}")

        raw_glb = src_glb.read_bytes()
        dst_glb.parent.mkdir(parents=True, exist_ok=True)
        with http_files.sibling_stage(dst_glb) as stage:
            stage.write_bytes(raw_glb)
            http_files.atomic_replace(stage, dst_glb)

        src_meta = _read_meta(src_meta_path)
        dst_meta = {
            k: v
            for k, v in src_meta.items()
            if k not in ("version", "error", "auto_error", "auto_failed_at")
        }
        dst_meta["status"] = "done"
        dst_meta["copied_from"] = source_item_id
        if "created_at" not in dst_meta:
            dst_meta["created_at"] = utc_now_iso()
        _write_meta(dst_meta_path, dst_meta)

    return mesh_meta(item_id) or dst_meta


def delete(item_id: str) -> bool:
    """Remove ``model.glb`` and ``model.json`` for ``item_id``; return ``False`` when neither existed."""
    glb_path, meta_path = mesh_paths(item_id)
    with keyed_lock("item_mesh", item_id):
        existed = glb_path.exists() or meta_path.exists()
        glb_path.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        return existed


_AUTO_LOCK = threading.Lock()
_AUTO_IN_FLIGHT: set[str] = set()


def _record_auto_failure(item_id: str, error_msg: str) -> None:
    """Persist ``auto_error`` and ``auto_failed_at`` in ``model.json``: why "Make image and mesh" made none."""
    err = (str(error_msg) or "automatic asset generation failed")[:300]
    try:
        with keyed_lock("item_mesh", item_id), write_gate.writing():
            item = get_item(item_id)
            if not item:
                return
            if not item.get("_shared"):
                from app.core import paths
                if not paths.get_storage_dir().is_dir():
                    return
            glb_path, meta_path = mesh_paths(item_id)
            if glb_path.is_file():
                return
            prior = _read_meta(meta_path)
            status = prior.get("status")
            if status in (None, "", "running"):
                status = "none"
            _write_meta(
                meta_path,
                {
                    **{k: v for k, v in prior.items() if k != "step"},
                    "status": status,
                    "auto_error": err,
                    "auto_failed_at": utc_now_iso(),
                },
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Item mesh %s: failed to record auto_error: %s", item_id, exc)


def _mark_image_step(item_id: str, running: bool) -> bool:
    """The mesh record while its missing item image is rendered: "running" with ``step`` "image" — the tab says so and a
    restart takes it up again. False, with nothing written, when a mesh job of the item started meanwhile. Off: a mark nobody
    replaced goes."""
    glb_path, meta_path = mesh_paths(item_id)
    with write_gate.writing(), _START_LOCK:
        before = _read_meta(meta_path)
        if running and before.get("status") == "running":
            return False
        record = {k: v for k, v in before.items() if k not in ("error", "auto_error", "auto_failed_at", "step")}
        if running:
            _write_meta(meta_path, {**record, "status": "running", "step": "image", "started_at": utc_now_iso()})
        elif before.get("step") == "image" and get_item(item_id):
            _write_meta(meta_path, {**record, "status": "done" if glb_path.is_file() else "none"})
    return True


def _auto_assets_worker(item_id: str) -> None:
    """Background worker: render missing item image, then queue default 3D mesh generation."""
    from app.core.item_images import generate_item_image_sync

    try:
        item = get_item(item_id)
        if not item or not item.get("world_placeable"):
            return

        if not (item.get("image") and get_item_image_path(item_id)):
            try:
                ok = generate_item_image_sync(item_id)
            except Exception as exc:  # noqa: BLE001
                err = (str(exc) or type(exc).__name__)[:300]
                logger.warning("Automatic item image generation for %s failed: %s", item_id, err)
                _record_auto_failure(item_id, err)
                return
            if not ok:
                logger.warning("Automatic item image generation for %s produced no image", item_id)
                _record_auto_failure(item_id, "item image generation failed")
                return

        fresh = get_item(item_id)
        if not fresh or not fresh.get("world_placeable"):
            return
        glb_path, meta_path = mesh_paths(item_id)
        meta = _read_meta(meta_path)
        if glb_path.is_file() or (meta.get("status") == "running" and meta.get("step") != "image"):
            return

        try:
            start_generate(item_id)
        except Exception as exc:  # noqa: BLE001
            err = (str(exc) or type(exc).__name__)[:300]
            logger.warning("Automatic item mesh generation for %s failed to queue: %s", item_id, err)
            _record_auto_failure(item_id, err)
    except Exception as exc:  # noqa: BLE001
        logger.warning("World assets worker for %s crashed: %s", item_id, exc)
    finally:
        try:
            _mark_image_step(item_id, False)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Item mesh %s: the image mark stayed: %s", item_id, exc)
        with _AUTO_LOCK:
            _AUTO_IN_FLIGHT.discard(item_id)


def ensure_world_assets(item_id: str) -> str:
    """Start what a ``world_placeable`` item lacks: its image, then its 3D mesh with the defaults. Asked for by the
    button of the Mesh tab (an earlier failure does not stop it), for a job a restart interrupted and for an item a package
    makes (``inventory.add_item``) — never by the save of an editor.

    Returns one of ``"skipped"``, ``"present"``, ``"running"``, or ``"queued"``.
    Never raises.
    """
    try:
        from app.core import paths
        from app.imagegen.base import media_generation_enabled
        from app.models.inventory import safe_item_id

        iid = safe_item_id(item_id) if isinstance(item_id, str) else ""
        if not iid:
            return "skipped"
        try:
            paths.get_storage_dir()
        except paths.StorageNotInitialised:
            return "skipped"

        item = get_item(iid)
        if not item or not item.get("world_placeable"):
            return "skipped"

        glb_path, meta_path = mesh_paths(iid)
        with _AUTO_LOCK:
            if glb_path.is_file():
                return "present"
            if iid in _AUTO_IN_FLIGHT:
                return "running"
            meta = _read_meta(meta_path)
            if meta.get("status") == "running":
                return "running"
            if not media_generation_enabled():
                return "skipped"
            _AUTO_IN_FLIGHT.add(iid)

        worker = threading.Thread(
            target=_auto_assets_worker,
            args=(iid,),
            daemon=True,
            name=f"item-assets-{iid[:8]}",
        )
        try:
            if not _mark_image_step(iid, True):
                with _AUTO_LOCK:
                    _AUTO_IN_FLIGHT.discard(iid)
                return "running"
            worker.start()
        except BaseException:
            with _AUTO_LOCK:
                _AUTO_IN_FLIGHT.discard(iid)
            raise
        return "queued"
    except Exception as exc:  # noqa: BLE001
        logger.warning("ensure_world_assets(%r) failed: %s", item_id, exc)
        return "skipped"


def recover_interrupted() -> Dict[str, int]:
    """Boot step: reset mesh records a server restart left at ``running``.

    Mesh jobs run in daemon threads of this process, so at boot none can be
    running; a ``running`` record is an orphan that would disable Generate in
    the Mesh tab and make ``ensure_world_assets`` treat the item as in flight
    forever. Such a record becomes ``done`` when a published ``model.glb``
    exists (an interrupted reduce keeps the old mesh) and ``none`` otherwise,
    marked with ``interrupted_at`` — an interruption is no failure, so no
    ``auto_error`` is written — and the job of a world-placeable item without
    a mesh starts again. An item that only lacks a mesh is left alone: nobody
    asked for one. So is an item a variant has unchanged from its base: the
    base's mesh comes with a sync.
    """
    from app.models.inventory import list_items

    counts = {"reset": 0, "requeued": 0}
    try:
        items, carried = list_items(), variant_base.carried_objects()
    except Exception as exc:  # noqa: BLE001 — a boot step never stops the start
        logger.warning("Item mesh recovery: cannot list items: %s", exc)
        return counts
    for item in items:
        item_id = str(item.get("id") or "")
        if not item_id:
            continue
        try:
            glb_path, meta_path = mesh_paths(item_id)
            with keyed_lock("item_mesh", item_id), write_gate.writing():
                meta = _read_meta(meta_path)
                interrupted = meta.get("status") == "running"
                if interrupted:
                    record = {k: v for k, v in meta.items() if k not in ("started_at", "step")}
                    record["status"] = "done" if glb_path.is_file() else "none"
                    record["interrupted_at"] = utc_now_iso()
                    _write_meta(meta_path, record)
                    counts["reset"] += 1
            if (interrupted and item.get("world_placeable") and ("item", item_id) not in carried
                    and not glb_path.is_file()):
                if ensure_world_assets(item_id) == "queued":
                    counts["requeued"] += 1
        except Exception as exc:  # noqa: BLE001 — one broken item never stops the sweep
            logger.warning("Item mesh recovery for %s failed: %s", item_id, exc)
    if counts["reset"] or counts["requeued"]:
        logger.info("Item mesh recovery: %d interrupted record(s) reset, %d generation(s) started again",
                    counts["reset"], counts["requeued"])
    return counts
