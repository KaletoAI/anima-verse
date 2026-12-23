"""Screens, holograms and effects as library props (Paket 6): strict spec check, store, rebuild.

Like a neon sign (``sign_props``) each is an ordinary prop — placement, light,
undo and wet reflections are the prop's. The variant carries its spec
(``screen`` / ``hologram`` / ``effect``: steam or a string of lanterns) and ``motion``, the block the payload sends to the
client. A gallery picture or a picture made from a prompt is COPIED into the
prop (``pictures/<hash>.webp``, named in the frame's ``stored``): the screen
survives a deleted gallery picture and travels with an export.
"""
from __future__ import annotations

import copy
import hashlib
import io
import logging
import math
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core import effect_mesh, motion_mesh, sign_font, sign_props, small_motion, write_gate

logger = logging.getLogger(__name__)

KINDS = ("screen", "hologram", "effect")
SCREEN_MODES = ("slideshow", "scroll", "ticker", "flicker")
TRANSITIONS = ("cut", "fade")
GLITCHES = ("none", "rare", "often")
SCROLL_DIRS = ("left", "right", "up", "down")
HOLO_MODES = ("turn", "bob", "still")
FRAMES_MAX = 8
TICKER_TEXT_MAX = 120
SIZE_M = (0.3, 20.0)
INTERVAL_S = (1.0, 120.0)
SPEED_MPS = (0.05, 3.0)
PERIOD_S = (2.0, 120.0)
SCREEN_KEYS = ("size_m", "mount", "frames", "mode", "interval_s", "transition", "scroll", "ticker", "glitch", "back_color", "light")
HOLO_KEYS = ("source", "size_m", "color", "mode", "period_s", "flicker", "scanlines", "light")
EFFECT_KEYS = ("effect", *small_motion.STEAM_KEYS, "length_m", "sag_m", "colors", *small_motion.SWAY_KEYS, "light")
_STRING_COLORS = {"lanterns": ["#ff4a2a"], "bunting": ["#d23b3b", "#e8c33a", "#2f7fd0"], "laundry": ["#d8d4cc", "#5b6f8a", "#9a4a46"]}
LENGTH_M = (1.0, 30.0)
SAG_M = (0.0, 5.0)
_BOARD_KEYS = ("text", "glyphs", "colors", "back_color", "style")
PROMPT_MAX = 600
#: What the prop editor starts a new one with.
DEFAULTS = {"screen": {"size_m": [2.0, 1.2], "frames": [{"text": "OPEN", "colors": ["#33d6ff"]}]},
            "hologram": {"size_m": [1.2, 1.2], "source": {"glyph": "bowl"}},
            "effect": {"effect": "steam"}}
PICTURE_DIR = "pictures"
_STORED = re.compile(r"^[0-9a-f]{16}\.webp$")
#: What a picture shows until it is made.
_WAITING = {"text": "", "glyphs": ["frame_rect"], "colors": ["#2a3a44"], "back_color": "#05070a", "style": "tube"}


def _only(raw: Any, keys, what: str) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"{what} must be an object")
    unknown = sorted(set(raw) - set(keys))
    if unknown:
        raise ValueError(f"unknown {what} key(s) {', '.join(unknown)} — allowed: " + ", ".join(keys))
    return raw


def _number(value: Any, limits: Tuple[float, float], key: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not limits[0] <= value <= limits[1]:
        raise ValueError(f"'{key}' must be a number {limits[0]:g}…{limits[1]:g}")
    return round(float(value), 3)


def _flag(raw: Dict[str, Any], key: str, default: bool) -> bool:
    value = raw.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"'{key}' must be true or false")
    return value


def _size(raw: Dict[str, Any]) -> List[float]:
    size = raw.get("size_m")
    if not isinstance(size, (list, tuple)) or len(size) != 2:
        raise ValueError(f"'size_m' must be [width, height], each {SIZE_M[0]:g}…{SIZE_M[1]:g} m")
    return [_number(v, SIZE_M, "size_m") for v in size]


def _frame(raw: Any, size: List[float], index: int) -> Dict[str, Any]:
    kind = next((k for k in ("image", "prompt") if isinstance(raw, dict) and k in raw), "")
    if kind:
        _only(raw, (kind, "stored"), f"frame {index}")
        stored = raw.get("stored")
        if stored is not None and not (isinstance(stored, str) and _STORED.match(stored)):
            raise ValueError(f"frame {index}: 'stored' is written by the server")
        out: Dict[str, Any] = {"stored": stored} if stored else {}
        if kind == "prompt":
            text = raw["prompt"].strip() if isinstance(raw["prompt"], str) else ""
            if not text or len(text) > PROMPT_MAX:
                raise ValueError(f"frame {index}: 'prompt' must be 1…{PROMPT_MAX} characters")
            return {"prompt": text, **out}
        image = _only(raw["image"], ("location_id", "file"), f"frame {index} image")
        if not all(isinstance(image.get(k), str) and image[k] for k in ("location_id", "file")):
            raise ValueError(f"frame {index}: image needs location_id and file (a gallery picture of a place)")
        if not stored:
            _gallery_file(image, index)
        return {"image": {"location_id": image["location_id"], "file": image["file"]}, **out}
    board = _only(raw, _BOARD_KEYS, f"frame {index}")
    try:
        spec = sign_props.check_spec({"colors": ["#ffffff"], "back_color": "#05060a", **board, "form": "band",
                                      "size_m": [min(v, sign_props.SIZE_M[1]) for v in size]})
    except ValueError as exc:
        raise ValueError(f"frame {index}: {exc}") from None
    return {k: spec[k] for k in _BOARD_KEYS}


def check_screen(raw: Any) -> Dict[str, Any]:
    """STRICT: the canonical spec, or ValueError naming the first unusable value."""
    _only(raw, SCREEN_KEYS, "screen")
    size = _size(raw)
    frames = raw.get("frames")
    if not isinstance(frames, list) or not 1 <= len(frames) <= FRAMES_MAX:
        raise ValueError(f"'frames' must be a list of 1…{FRAMES_MAX} pictures")
    mode = sign_props._one_of(raw, "mode", SCREEN_MODES, "slideshow")
    spec: Dict[str, Any] = {
        "size_m": size, "mount": sign_props._one_of(raw, "mount", sign_props.MOUNTS, "wall"),
        "frames": [_frame(f, size, i) for i, f in enumerate(frames)], "mode": mode,
        "interval_s": _number(raw.get("interval_s", 6), INTERVAL_S, "interval_s"),
        "transition": sign_props._one_of(raw, "transition", TRANSITIONS, "cut"),
        "glitch": sign_props._one_of(raw, "glitch", GLITCHES, "none"),
        "back_color": sign_props._colour(raw.get("back_color", "#15151a"), "back_color")}
    for key in ("scroll", "ticker"):
        if key in raw and mode != key:
            raise ValueError(f"'{key}' needs mode {key}")
    if mode == "scroll":
        scroll = _only(raw.get("scroll") or {}, ("dir", "speed_mps"), "scroll")
        spec["scroll"] = {"dir": sign_props._one_of(scroll, "dir", SCROLL_DIRS, "left"),
                          "speed_mps": _number(scroll.get("speed_mps", 0.4), SPEED_MPS, "speed_mps")}
    if mode == "ticker":
        ticker = _only(raw.get("ticker"), ("text", "color", "back_color", "speed_mps"), "ticker")
        text = ticker.get("text")
        if not isinstance(text, str) or not text.strip() or len(text.strip()) > TICKER_TEXT_MAX or "\n" in text:
            raise ValueError(f"ticker 'text' must be one line of 1…{TICKER_TEXT_MAX} characters")
        absent = sign_font.missing(text)
        if absent:
            raise ValueError("the letters have no " + " ".join(repr(c) for c in absent))
        spec["ticker"] = {"text": text.strip(), "color": sign_props._colour(ticker.get("color", "#ffd23f"), "ticker color"),
                          "back_color": sign_props._colour(ticker.get("back_color", "#0a0a0f"), "ticker back_color"),
                          "speed_mps": _number(ticker.get("speed_mps", 0.6), SPEED_MPS, "speed_mps")}
    if "light" in raw:
        spec["light"] = sign_props._light(raw["light"])
    return spec


def check_hologram(raw: Any) -> Dict[str, Any]:
    """STRICT, like :func:`check_screen`."""
    _only(raw, HOLO_KEYS, "hologram")
    size = _size(raw)
    source = _only(raw.get("source"), ("glyph", "text", "prop_id"), "source")
    if len(source) != 1:
        raise ValueError("'source' is ONE of {glyph}, {text} or {prop_id}")
    key, value = next(iter(source.items()))
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"source '{key}' must be a non-empty string")
    if key == "prop_id":
        source_models(value)
    else:
        sign_props.check_spec({("glyphs" if key == "glyph" else "text"): [value] if key == "glyph" else value,
                               "size_m": [min(v, sign_props.SIZE_M[1]) for v in size], "colors": ["#ffffff"]})
    spec: Dict[str, Any] = {
        "source": {key: value.strip()}, "size_m": size,
        "color": sign_props._colour(raw.get("color", "#38e8ff"), "color"),
        "mode": sign_props._one_of(raw, "mode", HOLO_MODES, "turn"),
        "period_s": _number(raw.get("period_s", 12), PERIOD_S, "period_s"),
        "flicker": _flag(raw, "flicker", True), "scanlines": _flag(raw, "scanlines", True)}
    if "light" in raw:
        spec["light"] = sign_props._light(raw["light"])
    return spec


def check_effect(raw: Any) -> Dict[str, Any]:
    """STRICT: steam, or a string hung between two points (cable, lanterns, bunting, laundry)."""
    _only(raw, EFFECT_KEYS, "effect")
    kind = raw.get("effect")
    if kind not in effect_mesh.EFFECTS:
        raise ValueError("'effect' must be one of " + ", ".join(effect_mesh.EFFECTS))
    allowed = small_motion.STEAM_KEYS if kind == "steam" else ("length_m", "sag_m", *small_motion.SWAY_KEYS) + (
        () if kind == "cable" else ("colors",)) + (("light",) if kind == "lanterns" else ())
    foreign = next((k for k in raw if k != "effect" and k not in allowed), "")
    if foreign:
        raise ValueError(f"'{foreign}' does not go with {kind} — it takes: " + ", ".join(allowed))
    if kind == "steam":
        return {"effect": kind, **small_motion.check_steam(raw)}
    length = _number(raw.get("length_m", 6), LENGTH_M, "length_m")
    sag = _number(raw.get("sag_m", round(0.06 * length, 2)), SAG_M, "sag_m")
    if sag > length / 3:
        raise ValueError(f"'sag_m' must be at most a third of the length ({length / 3:.2f} m)")
    spec: Dict[str, Any] = {"effect": kind, "length_m": length, "sag_m": sag, **small_motion.check_swing(raw)}
    if kind != "cable":
        colors = raw.get("colors", _STRING_COLORS[kind])
        if not isinstance(colors, list) or not 1 <= len(colors) <= 6:
            raise ValueError("'colors' must be a list of 1…6 colours")
        spec["colors"] = [sign_props._colour(c, "colors") for c in colors]
    if "light" in raw:
        spec["light"] = sign_props._light(raw["light"])
    return spec


CHECK = {"screen": check_screen, "hologram": check_hologram, "effect": check_effect}


def source_models(prop_id: str) -> Dict[str, Tuple[bytes, Any]]:
    """The two tiers a hologram copies from a library prop, or ValueError."""
    from app.core import props
    meta = props.read_sidecar(prop_id, read_only=True) if props.safe_prop_id(prop_id) == prop_id else None
    if not meta:
        raise ValueError(f"no prop {prop_id!r} to show as a hologram")
    entry = props._variant_list(meta)[0]
    if any(entry.get(k) for k in ("building", *KINDS)):
        raise ValueError(f"{prop_id} is a building, screen, hologram or effect — take an ordinary prop")
    out = {tier: props.model_path(prop_id, tier) for tier in ("full", "low")}
    if not all(out.values()):
        raise ValueError(f"{prop_id} has no model yet")
    return {tier: (path.read_bytes(), props.file_areas(path)["rotation"]) for tier, path in out.items()}


def _gallery_file(ref: Dict[str, Any], index: int) -> Path:
    from app.models.world import get_gallery_dir, get_location_by_id, list_gallery_images
    if not get_location_by_id(ref["location_id"]) or ref["file"] not in list_gallery_images(ref["location_id"]):
        raise ValueError(f"frame {index}: place {ref['location_id']} has no gallery picture {ref['file']!r}")
    return get_gallery_dir(ref["location_id"]) / ref["file"]


def _keep_picture(prop_id: str, data: bytes) -> str:
    """Copy a picture into the prop, at most 1024 px; returns its name."""
    from PIL import Image, ImageOps
    from app.core import props
    with Image.open(io.BytesIO(data)) as raw:
        image = ImageOps.exif_transpose(raw).convert("RGB")
    image.thumbnail((1024, 1024))
    out = io.BytesIO()
    image.save(out, "WEBP", quality=90)
    name = hashlib.sha256(out.getvalue()).hexdigest()[:16] + ".webp"
    folder = props.prop_dir(prop_id) / PICTURE_DIR
    folder.mkdir(exist_ok=True)
    (folder / name).write_bytes(out.getvalue())
    return name


def picture_files(prop_id: str, entry: Dict[str, Any]) -> List[Path]:
    """The stored pictures a screen variant shows (for exports)."""
    from app.core import props
    folder = props.prop_dir(prop_id)
    names = [f.get("stored") for f in (entry.get("screen") or {}).get("frames") or []]
    return [folder / PICTURE_DIR / n for n in names if n and (folder / PICTURE_DIR / n).is_file()] if folder else []


def _picture(prop_id: str, frame: Dict[str, Any], size: List[float], index: int):
    if "image" not in frame and "prompt" not in frame:
        return motion_mesh.draw_board(frame, size)
    if not frame.get("stored"):
        return motion_mesh.draw_board(_WAITING, size)
    from app.core import props
    path = props.prop_dir(prop_id) / PICTURE_DIR / frame["stored"]
    if not path.is_file():
        raise ValueError(f"frame {index}: its stored picture is gone — set the frame again")
    return motion_mesh.fit_picture(path.read_bytes(), size)


def moves(prop_id: str) -> str:
    """How every placement of the prop moves by itself, in words; '' = it stands."""
    made, own = of_prop(prop_id), small_motion.of_prop(prop_id)
    return describe(made[0], made[1]) if made else small_motion.describe(own) if own else ""


def build(prop_id: str, kind: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    """The built model of a CHECKED spec with its ``motion`` block. ValueError
    when a picture or the source prop is gone."""
    seed = int(hashlib.md5(prop_id.encode()).hexdigest()[:6], 16)
    if kind == "effect":
        built = effect_mesh.build(spec)
        # The payload gives every placement a seed of its own (small_motion.payload).
        built["motion"] = ({"kind": "steam", "at": [0.0, 0.0, 0.0], **{k: spec[k] for k in small_motion.STEAM_KEYS}}
                           if spec["effect"] == "steam" else
                           {"kind": "sway", "pivot": "top", "axis": "x", **{k: spec[k] for k in small_motion.SWAY_KEYS}})
        return built
    if kind == "hologram":
        built = motion_mesh.build_hologram(spec, source_models(spec["source"]["prop_id"]) if "prop_id" in spec["source"] else {})
        built["motion"] = {"kind": kind, "mode": spec["mode"], "period_s": spec["period_s"],
                           "amplitude_m": round(min(0.3, 0.08 * spec["size_m"][1]), 3) if spec["mode"] == "bob" else 0.0,
                           "flicker": spec["flicker"], "scanlines": spec["scanlines"], "color": spec["color"], "seed": seed}
        return built
    built = motion_mesh.build_screen(spec, [_picture(prop_id, f, spec["size_m"], i) for i, f in enumerate(spec["frames"])])
    way = spec.get("scroll") or spec.get("ticker") or {}
    run = built["ticker_run_m"] or spec["size_m"][way.get("dir") in ("up", "down")]
    built["motion"] = {"kind": kind, "frames": len(spec["frames"]), "mode": spec["mode"], "interval_s": spec["interval_s"],
                       "transition": spec["transition"], "speed_mps": way.get("speed_mps", 0.0), "run_m": run,
                       "dir": way.get("dir", "left"), "glitch": spec["glitch"], "colors": built["colors"], "seed": seed}
    return built


def describe(kind: str, spec: Dict[str, Any]) -> str:
    """One short line for the listings."""
    if kind == "effect":
        if spec["effect"] == "steam":
            return "effect " + small_motion.describe({"kind": "steam", **spec})
        return (f"effect {spec['effect']} {spec['length_m']:g} m long, sag {spec['sag_m']:g} m"
                + (" " + "/".join(spec["colors"]) if spec.get("colors") else "") + f", sways ±{spec['amplitude_deg']:g}°")
    if kind == "hologram":
        (key, value), = spec["source"].items()
        return f'hologram {key} "{value}" {spec["color"]} {spec["mode"]}' + (" flicker" if spec["flicker"] else "")
    shown = ["picture" if "image" in f else ("picture" if f.get("stored") else "picture not made yet") if "prompt" in f
             else '"' + f["text"].replace("\n", " / ") + '"' if f.get("text") else "+".join(f["glyphs"])
             for f in spec["frames"]]
    tail = f' ticker "{spec["ticker"]["text"][:40]}"' if "ticker" in spec else ""
    return (f"screen {spec['mode']} {len(shown)} frame{'s' if len(shown) != 1 else ''} every {spec['interval_s']:g} s: "
            + ", ".join(shown) + tail + (f" · glitch {spec['glitch']}" if spec["glitch"] != "none" else ""))


def of_prop(prop_id: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """``(kind, spec)`` of a screen, hologram or effect, else None."""
    from app.core import props
    meta = props.read_sidecar(prop_id, read_only=True)
    entry = props._variant_list(meta)[0] if meta else {}
    return next(((k, copy.deepcopy(entry[k])) for k in KINDS if entry.get(k)), None)


def store(prop_id: str, kind: str, spec: Dict[str, Any], *, light: Any = "auto") -> None:
    """Build and publish; ``light`` keeps one set by hand (``"auto"`` = the spec's)."""
    from app.core import props
    from app.core.scene_recipe import invalidate_prop_lib_token
    if kind == "screen":
        spec = {**spec, "frames": [
            {**f, "stored": _keep_picture(prop_id, _gallery_file(f["image"], i).read_bytes())}
            if "image" in f and not f.get("stored") else f for i, f in enumerate(spec["frames"])]}
    built = build(prop_id, kind, spec)
    chosen = sign_props.final_light(spec, built["light"]) if light == "auto" else light
    old = of_prop(prop_id)
    props.save_sign(prop_id, 0, spec, built, chosen, motion_mesh.fingerprint(spec),
                    (describe(*old) if old else "", describe(kind, spec)), key=kind)
    invalidate_prop_lib_token()


def hand_light(prop_id: str, kind: str, spec: Dict[str, Any]) -> Any:
    """The stored light when somebody changed it, else ``"auto"``."""
    from app.core import props
    stored = props.variant_light(prop_id, 0)
    return "auto" if stored == sign_props.final_light(spec, build(prop_id, kind, spec)["light"]) else stored


def create(name: str, kind: str, spec: Dict[str, Any], *, prop_id: str = "") -> Dict[str, Any]:
    """The new prop; a failure removes the half-made one again."""
    from app.core import props
    record = props.create_prop(
        name=name, category="signs", tags=[kind, "motion"], description=describe(kind, spec), source=f"{kind}_build",
        mount="wall" if spec.get("mount") == "wall" else "floor", prop_id=prop_id, width_m=1, depth_m=1, height_m=1)
    try:
        store(record["id"], kind, spec)
    except Exception:
        props.delete_prop(record["id"])
        raise
    return props.read_sidecar(record["id"], read_only=True)


# ── Pictures from a prompt ──────────────────────────────────────────────

def lacking(prop_id: str) -> List[str]:
    """The prompts of a screen whose picture is not made yet."""
    found = of_prop(prop_id)
    if not found or found[0] != "screen":
        return []
    return list(dict.fromkeys(f["prompt"] for f in found[1]["frames"] if "prompt" in f and not f.get("stored")))


def _render(prop_id: str, prompt: str, size: List[float]) -> bytes:
    """One picture through the image routing of prop pictures (occasion ``prop``)."""
    from app.imagegen.routing import run_routed
    from app.imagegen.service import get_image_service
    svc = get_image_service()
    scale = 1024 / max(size)
    params = {"width": max(256, 64 * round(size[0] * scale / 64)), "height": max(256, 64 * round(size[1] * scale / 64))}

    def render(backend):
        return svc.run_on_backend(backend, op=lambda b: svc.run_on_backend_channel(
            b, lambda: b.generate(prompt, "", dict(params), log_meta={
                "agent_name": f"Prop {prop_id}", "original_prompt": prompt, "auto_enhance": False}),
            task_type="prop_source", agent_name="system", label=f"Screen picture: {prop_id}"))

    (images, _used), _route = run_routed("prop", render, pool=svc.pool)
    if not images or not isinstance(images[0], bytes):
        raise RuntimeError("the backend delivered no picture")
    return images[0]


def _land(prop_id: str, prompt: str, data: bytes) -> None:
    """Put a finished picture into every frame that still asks for it."""
    from app.core import props
    with write_gate.writing(), props._author_mutex(prop_id):
        found = of_prop(prop_id)
        if not found or found[0] != "screen":
            return
        spec = found[1]
        due = [f for f in spec["frames"] if f.get("prompt") == prompt and not f.get("stored")]
        if not due:
            return
        light = hand_light(prop_id, "screen", spec)
        name = _keep_picture(prop_id, data)
        for frame in due:
            frame["stored"] = name
        store(prop_id, "screen", spec, light=light)


def request_pictures(prop_id: str) -> bool:
    """Make the missing pictures in the background; False when there is nothing
    to make, media are off or this prop is already being worked on."""
    from app.core import props
    from app.imagegen.base import media_generation_enabled
    if not lacking(prop_id) or not media_generation_enabled():
        return False
    key = props._gen_key(prop_id, 0, "")
    with props._lock:
        if key in props._generating:
            return False
        props._generating.add(key)

    def run() -> None:
        from app.core.task_queue import get_task_queue
        queue, error, task = get_task_queue(), "", ""
        try:
            task = queue.track_start("prop_source", f"Screen pictures: {prop_id}", start_running=True)
            tried: set = set()
            while due := [p for p in lacking(prop_id) if p not in tried]:
                tried.add(due[0])
                _land(prop_id, due[0], _render(prop_id, due[0], of_prop(prop_id)[1]["size_m"]))
        except Exception as exc:  # noqa: BLE001 — the screen keeps its placeholder, the task says why
            error = str(exc) or type(exc).__name__
            logger.warning("Screen %s: picture not made: %s", prop_id, error)
        finally:
            with props._lock:
                props._generating.discard(key)
            if task:
                queue.track_finish(task, error=error)

    threading.Thread(target=run, daemon=True, name=f"screen-{prop_id}").start()
    return True
