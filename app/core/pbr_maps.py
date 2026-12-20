"""Pure PBR map normalization and ORM packing (Godot / glTF / Three.js OpenGL Y+).

No app imports beyond logging: converts the 5 raw images from an AI-Hub
material estimator (basecolor, normal, height, roughness, ao) into the 4 stored
PNG maps (basecolor, normal in OpenGL Y+ convention, glTF-packed ORM with
R=ao / G=roughness / B=metalness, and 16-bit grayscale height).
"""
import io
import logging
import math
from typing import Dict, List, Tuple

import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)

MAP_ORDER: Tuple[str, ...] = ("basecolor", "normal", "height", "roughness", "ao")
STORED_MAPS: Tuple[str, ...] = ("basecolor", "normal", "orm", "height")


def _metalness_byte(metalness: float) -> int:
    if isinstance(metalness, bool):
        raise ValueError("metalness must be a float, not bool")
    val = float(metalness)
    if not math.isfinite(val):
        raise ValueError(f"metalness must be finite, got {metalness!r}")
    clamped = min(1.0, max(0.0, val))
    return int(round(clamped * 255.0))


def _encode_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def flip_green(rgb_uint8_array: np.ndarray) -> np.ndarray:
    """Invert the green channel (G → 255 − G) to convert DirectX (Y-) ↔ OpenGL (Y+) normals."""
    arr = np.asarray(rgb_uint8_array)
    if arr.dtype != np.uint8 or arr.ndim < 1 or arr.shape[-1] != 3:
        raise ValueError("flip_green requires a uint8 RGB array with trailing dimension 3")
    out = arr.copy()
    out[..., 1] = np.uint8(255) - out[..., 1]
    return out


def normalize_set(
    raw: List[bytes],
    *,
    normal_convention: str,
    metalness: float,
    size: int = 1024,
) -> Dict[str, bytes]:
    """Normalize 5 raw map images into 4 square PNGs: basecolor, normal, orm, height."""
    if not isinstance(raw, (list, tuple)) or len(raw) != len(MAP_ORDER):
        count = len(raw) if isinstance(raw, (list, tuple)) else type(raw).__name__
        raise ValueError(f"Expected {len(MAP_ORDER)} maps in order {MAP_ORDER}, got {count}")
    conv = str(normal_convention or "").strip().lower()
    if conv not in ("directx", "opengl"):
        raise ValueError(f"normal_convention must be 'directx' or 'opengl', got {normal_convention!r}")
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        raise ValueError(f"size must be a positive integer, got {size!r}")
    metal_b = _metalness_byte(metalness)

    decoded: Dict[str, Image.Image] = {}
    sizes = set()
    for name, blob in zip(MAP_ORDER, raw):
        if not isinstance(blob, (bytes, bytearray)) or not blob:
            raise ValueError(f"Map '{name}' bytes are empty")
        try:
            with Image.open(io.BytesIO(blob)) as opened:
                opened.load()
                img = opened.copy()
        except Exception as exc:
            raise ValueError(f"Map '{name}' could not be decoded: {exc}") from exc
        w, h = img.size
        if w <= 0 or h <= 0 or w != h:
            raise ValueError(f"Map '{name}' must be square, got {w}x{h}")
        decoded[name] = img
        sizes.add((w, h))

    if len(sizes) != 1:
        raise ValueError(
            "All 5 input maps must share the same square dimensions, got "
            + ", ".join(f"{k}={decoded[k].size[0]}x{decoded[k].size[1]}" for k in MAP_ORDER)
        )

    target = (size, size)

    # 1. basecolor (RGB 8-bit)
    bc = decoded["basecolor"].convert("RGB")
    if bc.size != target:
        bc = bc.resize(target, Image.Resampling.LANCZOS)
    basecolor_png = _encode_png(bc)

    # 2. normal (RGB 8-bit, OpenGL Y+ convention: flip green iff source is directx)
    nm = decoded["normal"].convert("RGB")
    if nm.size != target:
        nm = nm.resize(target, Image.Resampling.LANCZOS)
    nm_arr = np.asarray(nm, dtype=np.uint8)
    if conv == "directx":
        nm_arr = flip_green(nm_arr)
    normal_png = _encode_png(Image.fromarray(nm_arr))

    # 3. height (16-bit grayscale PNG, mode I;16; 8-bit sources scaled ×257)
    ht = decoded["height"]
    if ht.mode.startswith("I"):
        ht_arr = np.clip(np.asarray(ht, dtype=np.float64), 0.0, 65535.0)
    else:
        ht_gray = ht if ht.mode == "L" else ht.convert("L")
        ht_arr = np.asarray(ht_gray, dtype=np.float64) * 257.0
    if ht.size != target:
        ht_resized = Image.fromarray(ht_arr.astype(np.float32)).resize(
            target, Image.Resampling.LANCZOS
        )
        ht_arr = np.asarray(ht_resized, dtype=np.float64)
    ht_u16 = np.ascontiguousarray(np.clip(np.rint(ht_arr), 0.0, 65535.0), dtype=np.uint16)
    ht_img = Image.fromarray(ht_u16)
    if ht_img.mode != "I;16":
        ht_img = ht_img.convert("I;16")
    height_png = _encode_png(ht_img)

    # 4. ORM (RGB 8-bit: R=ao, G=roughness, B=metalness)
    rg = decoded["roughness"] if decoded["roughness"].mode == "L" else decoded["roughness"].convert("L")
    if rg.size != target:
        rg = rg.resize(target, Image.Resampling.LANCZOS)
    ao = decoded["ao"] if decoded["ao"].mode == "L" else decoded["ao"].convert("L")
    if ao.size != target:
        ao = ao.resize(target, Image.Resampling.LANCZOS)
    orm_arr = np.empty((size, size, 3), dtype=np.uint8)
    orm_arr[:, :, 0] = np.asarray(ao, dtype=np.uint8)
    orm_arr[:, :, 1] = np.asarray(rg, dtype=np.uint8)
    orm_arr[:, :, 2] = np.uint8(metal_b)
    orm_png = _encode_png(Image.fromarray(orm_arr))

    return {
        "basecolor": basecolor_png,
        "normal": normal_png,
        "orm": orm_png,
        "height": height_png,
    }


def repack_orm_metalness(orm_png: bytes, metalness: float) -> bytes:
    """Rewrite only the blue (metalness) channel of an existing ORM PNG."""
    if not isinstance(orm_png, (bytes, bytearray)) or not orm_png:
        raise ValueError("orm_png bytes are empty")
    metal_b = _metalness_byte(metalness)
    try:
        with Image.open(io.BytesIO(orm_png)) as opened:
            opened.load()
            rgb = opened.convert("RGB")
    except Exception as exc:
        raise ValueError(f"ORM PNG could not be decoded: {exc}") from exc
    w, h = rgb.size
    if w <= 0 or h <= 0 or w != h:
        raise ValueError(f"ORM map must be square, got {w}x{h}")
    arr = np.asarray(rgb, dtype=np.uint8).copy()
    arr[:, :, 2] = np.uint8(metal_b)
    return _encode_png(Image.fromarray(arr))
