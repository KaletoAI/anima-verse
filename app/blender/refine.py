"""Application-facing side of the Blender stage: what callers actually call.

``runner`` speaks in scripts and job directories; this is the layer that knows
what the app wants done and what belongs in a sidecar. Every model store
(characters, props) uses the SAME entry point, so a new store gets the whole
stage by calling one function rather than by copying a recipe.

Best-effort throughout: a host without Blender, a disabled refinement or a
failing script must never cost an asset that was just generated. Nothing here
modifies a mesh — measuring only reads.
"""
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from app.core import write_gate
from app.core.log import get_logger
from app.core.timeutils import utc_now_iso

logger = get_logger(__name__)


def _outcome_of(res: Dict[str, Any]) -> str:
    """The ``outcome`` of a ``runner.run`` answer (one without the key — a stand-in runner — by its ``ok``)."""
    from app.blender import outcome as oc
    return res.get("outcome") or (oc.OK if res.get("ok") else oc.CRASHED)


def measure_file(path: Path) -> Optional[Dict[str, Any]]:
    """Real geometry of a model file, or None when it could not be measured.

    Adds ``at`` and ``blender`` to what the script reports, so a stored
    measurement says when it was taken and by which version — a number whose
    origin is unknown cannot be trusted later.
    """
    from app.blender import runner
    res = runner.run("measure", inputs={"model": Path(path)})
    if not res.get("ok"):
        logger.debug("not measured (%s): %s", Path(path).name,
                     res.get("error"))
        return None
    data = dict(res["data"])
    data["at"] = utc_now_iso()
    data["blender"] = runner.version()
    return data


def attach_measurement(meta: Dict[str, Any], path: Path,
                       key: str = "measured") -> bool:
    """Measures ``path`` and puts the result in ``meta[key]``. True when it
    landed. The caller writes the sidecar — one write, not two."""
    data = measure_file(path)
    if data is None:
        return False
    meta[key] = data
    return True


# Where an untouched original goes before a refinement overwrites it. A
# SUBDIRECTORY, not a "<name>.raw.glb" sibling: the stores glob for
# "<signature>.*" to find and purge a model, and a sibling would answer that
# glob — the backup would start being served as if it were the model.
RAW_DIR_NAME = "raw"


def raw_backup_path(path: Path) -> Path:
    return Path(path).parent / RAW_DIR_NAME / Path(path).name


def apply_script(path: Path, script: str, params: Dict[str, Any], *,
                 validator: Optional[Callable[[bytes], Dict[str, Any]]] = None,
                 require_smaller: bool = True,
                 keep_original: bool = True,
                 base_joints_only: bool = False,
                 frame_allowance: Optional[Callable[[Dict[str, Any]], Dict[str, float]]] = None,
                 timeout_s: int = 0,
                 extra_inputs: Optional[Dict[str, Path]] = None,
                 finish: Optional[Callable[[bytes, bytes], bytes]] = None
                 ) -> Dict[str, Any]:
    """Runs a mesh-modifying script and swaps its result in ONLY if it earns it.

    Four gates, in order. The result must exist (a script that finds nothing to
    do declares no output), it must be smaller when ``require_smaller``, it must
    pass ``validator`` — the SAME check a freshly delivered model faces — and
    only then does it replace the file. Anything else leaves the original
    exactly as it was.

    The gates are the point. A GLB export can rewrite skins and joint order,
    and the 52-joint rule is unforgiving; a model that cost minutes of GPU must
    not die of an exporter detail. With ``keep_original`` the untouched file is
    kept under ``raw/`` first — an img2mesh bake is not reproducible, so
    without it a bad refinement would be final.

    Returns ``{"ok", "applied", "data", "error", "outcome", "log_tail"}``.
    ``ok`` says the script ran, ``applied`` says the file on disk changed;
    ``outcome`` is the run's (``runner.run``), and ``REJECTED`` when a gate
    here turned the result down — a verdict about this model. ``extra_inputs`` are further
    read-only files handed to the script under their slot names (normalize's
    ``source``, the unrigged mesh); the model itself stays slot ``model``.
    A file replaced during the run keeps its new content: nothing is applied and the
    work is left due (``INTERRUPTED``).
    ``finish(original, result)`` may replace the script's result BEFORE the
    gates, so whatever it returns faces all of them.
    """
    import shutil
    import tempfile
    from app.blender import runner

    path = Path(path)
    from app.blender import outcome as oc
    out: Dict[str, Any] = {"ok": False, "applied": False, "data": {}, "error": "", "outcome": oc.OK,
                           "log_tail": ""}
    worked_on = write_gate.fingerprint(path)
    with tempfile.TemporaryDirectory(prefix="av-refine-") as tmp:
        res = runner.run(script, inputs={"model": path, **(extra_inputs or {})}, params=params,
                         out_dir=Path(tmp), timeout_s=timeout_s)
        out["data"] = res.get("data") or {}
        out["outcome"], out["log_tail"] = _outcome_of(res), res.get("log_tail") or ""
        if not res.get("ok"):
            out["error"] = res.get("error") or "script failed"
            return out
        out["ok"] = True
        produced = res.get("outputs", {}).get("model")
        if not produced:
            out["error"] = "nothing to do"
            return out

        result = Path(produced)
        blob = result.read_bytes()
        if finish is not None:
            blob = finish(path.read_bytes(), blob)
        if require_smaller and len(blob) >= path.stat().st_size:
            out["error"] = "result is not smaller"
            return out
        if validator is not None:
            verdict = validator(blob)
            if not verdict.get("ok"):
                out["outcome"] = oc.REJECTED
                out["error"] = ("refined model failed validation: "
                                + "; ".join(verdict.get("errors") or []))
                logger.warning("%s: %s — Original behalten", path.name,
                               out["error"])
                return out
        # The fifth gate, for rigged models: the joint frames must be the
        # SAME frames. A Blender round trip can rewrite them consistently —
        # rest pose and joint count stay valid, but the clients apply the
        # shared clips into these local frames and the figure animates
        # broken. Only a refinement that preserves them may swap in.
        if path.suffix.lower() == ".glb":
            from app.core.model_validate import rig_frames_preserved
            allowed = frame_allowance(out["data"]) if frame_allowance else None
            frames = rig_frames_preserved(path.read_bytes(), blob,
                                          base_joints_only=base_joints_only,
                                          allowed_deg=allowed)
            if not frames.get("ok"):
                out["outcome"] = oc.REJECTED
                out["error"] = ("refined model rewrote the rig frames: "
                                + "; ".join(frames.get("errors") or []))
                logger.warning("%s: %s — Original behalten", path.name,
                               out["error"])
                return out

        with write_gate.writing():
            if write_gate.fingerprint(path) != worked_on:
                out["outcome"] = oc.INTERRUPTED
                out["error"] = "the model was replaced during the run"
                logger.info("%s: %s not applied — %s", path.name, script, out["error"])
                return out
            if keep_original:
                backup = raw_backup_path(path)
                # Only the FIRST time: a second run must not overwrite the true
                # original with an already-refined file.
                if not backup.exists():
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, backup)
            import os
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".refine-", delete=False) as stream:
                staged = Path(stream.name)
                stream.write(blob)
            try:
                os.replace(staged, path)
            finally:
                staged.unlink(missing_ok=True)
        out["applied"] = True
        logger.info("%s: %s angewandt (%d -> %d bytes)", path.name, script,
                    out["data"].get("before", {}).get("file_bytes", 0), len(blob))
    return out


# JPEG quality of a normal map, without chroma subsampling: its colours are directions, and a generated body's relief
# is only a few degrees deep. On a baked 4096² body (median tilt 4.7°) quality 75 with 4:2:0 turned one texel in a
# hundred by 10°; this setting keeps that at 3.5° for about 1.6 MB more.
NORMAL_MAP_QUALITY = 95


def keep_normal_maps(original: bytes, result: bytes) -> bytes:
    """``result`` with every normal map encoded again from the ``original`` GLB's, at ``NORMAL_MAP_QUALITY`` — a map
    that already was a JPEG of that size is taken over byte for byte. Materials are paired by name; anything that
    cannot be paired or read keeps what the re-encode made of it."""
    import io
    from PIL import Image
    from app.core import glb_mesh
    from app.core.face_cleanup import _replace_image
    from app.core.model_validate import texture_image_index

    def normal_infos(gltf: dict) -> Dict[str, dict]:
        materials = gltf.get("materials") or []
        names = [m.get("name") for m in materials]
        return {m["name"]: m["normalTexture"] for m in materials
                if m.get("name") and names.count(m["name"]) == 1 and isinstance(m.get("normalTexture"), dict)}

    try:
        before, after = glb_mesh._parse(original, "Original"), glb_mesh._parse(result, "Result")
        sources, gltf = normal_infos(before["gltf"]), after["gltf"]
        binary, done = bytearray(after["bin"]), set()
        for name, info in normal_infos(gltf).items():
            index = texture_image_index(gltf, gltf["textures"][info["index"]])
            if name not in sources or index in done:
                continue
            payload, mime = glb_mesh._texture_bytes(before, sources[name], "normal")
            size = Image.open(io.BytesIO(glb_mesh._texture_bytes(after, info, "normal")[0])).size
            image = Image.open(io.BytesIO(payload))
            if mime != "image/jpeg" or image.size != size:
                image = image.convert("RGB")
                if image.size != size:
                    image = image.resize(size, Image.Resampling.LANCZOS)
                stream = io.BytesIO()
                image.save(stream, "JPEG", quality=NORMAL_MAP_QUALITY, subsampling=0)
                payload = stream.getvalue()
            binary = _replace_image(after, binary, index, payload)
            after["bin"] = bytes(binary)
            gltf["images"][index]["mimeType"] = "image/jpeg"
            done.add(index)
        return glb_mesh.pack_glb(gltf, bytes(binary)) if done else result
    except Exception as exc:                                  # noqa: BLE001 — the plain re-encode is still a valid model
        logger.warning("normal maps keep the re-encoded quality: %s", exc)
        return result


def retexture(path: Path,
              validator: Optional[Callable[[bytes], Dict[str, Any]]] = None
              ) -> Dict[str, Any]:
    """Re-encodes a GLB's textures to JPEG at the configured quality.

    The single biggest win available: 70–93 % of a generated GLB is texture,
    stored as uncompressed PNG. Geometry, UVs and rig are untouched, and
    images that need an alpha channel stay PNG. Normal maps are held to a
    higher quality (``keep_normal_maps``).
    """
    from app.core import config
    if Path(path).suffix.lower() not in (".glb", ".gltf"):
        return {"ok": False, "applied": False, "data": {},
                "error": f"retexture handles GLB, not {Path(path).suffix}"}
    params = {
        "jpeg_quality": config.get("image_generation.blender_jpeg_quality", 85),
        "max_texture_size": config.get(
            "image_generation.blender_max_texture_size", 0),
    }
    return apply_script(path, "retexture", params, validator=validator,
                        require_smaller=True, finish=keep_normal_maps,
                        keep_original=bool(config.get(
                            "image_generation.blender_keep_original", True)))


# What a distance mesh is built from, and how hard it may be reduced. The
# kinds are separate settings because they fail differently: a prop is a
# compact shape with evenly spread triangles, a room is flat walls beside a
# few small details, and a character is watched closely and in motion.
LOD_KINDS = ("character", "prop", "room", "building")


def lod_ratio(kind: str) -> float:
    """Configured target fraction for this kind of subject.

    A world that predates these settings has no value stored, and the fallback
    then comes from the SCHEMA — not from a second number written here, which
    would silently disagree with what the admin page shows as the default.
    """
    from app.core import config
    from app.core.config_schema import get_schema
    key = kind if kind in LOD_KINDS else "prop"
    field = f"blender_lod_ratio_{key}"
    fallback = 0.25
    try:
        fallback = float(
            get_schema()["image_generation"]["fields"][field]["default"])
    except (KeyError, TypeError, ValueError):
        pass
    try:
        return float(config.get(f"image_generation.{field}", fallback) or fallback)
    except (TypeError, ValueError):
        return fallback


def auto_retexture_enabled() -> bool:
    """Whether a freshly stored model is re-encoded without being asked."""
    from app.core import config
    return bool(config.get("image_generation.blender_auto_retexture", True))


def auto_normalize_enabled() -> bool:
    """Whether a freshly stored character mesh is normalised without being
    asked (plan-blender-veredelung.md § 2 — permanent pipeline step, not a
    one-off batch)."""
    from app.core import config
    return bool(config.get("image_generation.blender_auto_normalize", True))


def normalize(path: Path, target_height_m: float,
              validator: Optional[Callable[[bytes], Dict[str, Any]]] = None,
              repair_limb_weights: bool = False,
              posture_source: Optional[Path] = None
              ) -> Dict[str, Any]:
    """Scales a model to its real height, grounds it and bakes the transforms.

    The four gates of ``apply_script`` hold, minus the size gate — a
    normalisation moves vertices, it does not shrink files. The height basis
    (crown joint vs bounding box) is the script's call; what comes back in
    ``data`` (basis, scale, before/after) is what the sidecar keeps against a
    second run.

    ``posture_source`` is the UNRIGGED mesh the rigger was given: with it the
    script turns the trunk/neck/head chain back into that mesh's posture
    (the rigger re-poses into its own canonical rest and leans the chain by a
    noisy amount — ``normalize._restore_posture``); the pitch it applies per
    bone is reported under ``data["posture"]["applied"]`` and is, like the
    head untwist, the ONLY joint-frame change the frame gate lets through.
    """
    from app.core import config
    source = Path(posture_source) if posture_source else None
    return apply_script(path, "normalize",
                        {"target_height_m": float(target_height_m),
                         "repair_limb_weights": bool(repair_limb_weights)},
                        validator=validator, require_smaller=False,
                        keep_original=bool(config.get(
                            "image_generation.blender_keep_original", True)),
                        frame_allowance=normalize_allowance,
                        extra_inputs={"source": source} if source and source.is_file() else None)


def limb_weights(path: Path,
                 validator: Optional[Callable[[bytes], Dict[str, Any]]] = None
                 ) -> Dict[str, Any]:
    """Repair stored weights through the same validation and backup gates."""
    from app.core import config
    return apply_script(path, "limb_weights", {}, validator=validator,
                        require_smaller=False, keep_original=bool(config.get(
                            "image_generation.blender_keep_original", True)))


def hand_restore(path: Path, source: Path,
                 validator: Optional[Callable[[bytes], Dict[str, Any]]] = None
                 ) -> Dict[str, Any]:
    """Puts the fingers of a rigged humanoid back where the mesher had them (``scripts/hand_restore.py``).

    ``source`` is the UNRIGGED mesh the rigger was given. The script refuses a hand on its own gate (it must
    get better and nothing worse) and declares no output when no hand changed, so the file stays as it was.
    The gates of ``apply_script`` minus the size gate; NO frame allowance — only finger joint positions move,
    every joint keeps its local rest rotation, so the plain joint-frame gate must hold."""
    from app.core import config
    return apply_script(path, "hand_restore", {}, validator=validator, require_smaller=False,
                        keep_original=bool(config.get(
                            "image_generation.blender_keep_original", True)),
                        extra_inputs={"source": Path(source)})


def posture_match(path: Path, forward_deg: float, side_deg: float,
                  validator: Optional[Callable[[bytes], Dict[str, Any]]] = None
                  ) -> Dict[str, Any]:
    """Turns a rigged humanoid rigidly so its rest hips->head line leans
    ``forward_deg`` / ``side_deg`` (``scripts/posture_match.py``; the outfit
    body's posture match, ``app/core/outfit_body_posture.py``). The gates of
    ``apply_script`` minus the size gate; the frame gate lets exactly the
    reported turn through on the root bone (``posture_match_allowance``) —
    every other joint keeps its frame."""
    from app.core import config
    return apply_script(path, "posture_match",
                        {"forward_deg": float(forward_deg), "side_deg": float(side_deg)},
                        validator=validator, require_smaller=False,
                        keep_original=bool(config.get(
                            "image_generation.blender_keep_original", True)),
                        frame_allowance=posture_match_allowance)


def posture_match_allowance(data: Dict[str, Any]) -> Dict[str, float]:
    """The root bone's frame turned by the posture match ON PURPOSE: the
    reported ``applied_deg`` on the joint named ``root``; nothing else, and
    nothing for a non-finite or missing value."""
    import math
    from app.core.rig_contract import norm_bone_name
    try:
        deg = abs(float(data.get("applied_deg")))
    except (TypeError, ValueError):
        return {}
    root = str(data.get("root") or "")
    return {norm_bone_name(root): deg} if root and math.isfinite(deg) else {}


def head_twist_allowance(data: Dict[str, Any]) -> Dict[str, float]:
    """The joint-frame rotation normalize's head untwist applied ON PURPOSE.

    The frame gate of ``apply_script`` rejects any changed joint frame; the
    untwist turns Neck and then Head about their own axes and reports each
    angle under ``head_twist.applied``. Rotating a joint about its own axis
    after its parent was corrected moves its LOCAL frame by exactly that
    angle, so the allowance is the reported angle per joint. Nothing is
    allowed without a correction, and a non-finite value allows nothing.
    """
    import math
    twist = data.get("head_twist") or {}
    if not twist.get("corrected"):
        return {}
    out: Dict[str, float] = {}
    for joint, value in (twist.get("applied") or {}).items():
        if joint not in ("neck", "head"):
            continue
        try:
            deg = abs(float(value))
        except (TypeError, ValueError):
            continue
        if math.isfinite(deg):
            out[joint] = deg
    return out


def posture_allowance(data: Dict[str, Any]) -> Dict[str, float]:
    """The joint-frame pitch normalize's posture restore applied ON PURPOSE —
    per trunk/neck/head bone the angle under ``posture.applied``, same rule
    as ``head_twist_allowance``: nothing without a correction, nothing for a
    joint outside the chain, nothing non-finite."""
    import math
    posture = data.get("posture") or {}
    if not posture.get("corrected"):
        return {}
    out: Dict[str, float] = {}
    for joint, value in (posture.get("applied") or {}).items():
        if joint not in ("spine", "spine1", "spine2", "neck", "head"):
            continue
        try:
            deg = abs(float(value))
        except (TypeError, ValueError):
            continue
        if math.isfinite(deg):
            out[joint] = deg
    return out


def normalize_allowance(data: Dict[str, Any]) -> Dict[str, float]:
    """Everything normalize moved on purpose: the untwist (about the joint's
    own axis) and the posture pitch (about the medio-lateral axis) may both
    touch Neck and Head, and two rotations compose to at most the SUM of
    their angles — so a joint named by both gets the sum."""
    out = head_twist_allowance(data)
    for joint, deg in posture_allowance(data).items():
        out[joint] = out.get(joint, 0.0) + deg
    return out


def auto_bake_vc_enabled() -> bool:
    """Whether a vertex-colour mesh (Triposplat) is converted to a textured
    one on arrival — the step that makes the whole alias family usable."""
    from app.core import config
    return bool(config.get("image_generation.blender_auto_bake_vc", True))


def needs_vc_bake(path: Path) -> bool:
    """The Triposplat signature, read from the GLB header: colour in the
    vertices and no UVs. Only a positive finding answers True — an unreadable
    or non-GLB file is not this step's business."""
    if Path(path).suffix.lower() != ".glb":
        return False
    from app.core.model_validate import shrink_capability
    caps = (shrink_capability(Path(path)) or {}).get("caps") or {}
    return bool(caps.get("vertex_colors")) and not caps.get("uv")


def bake_vertex_colors(path: Path,
                       validator: Optional[Callable[[bytes], Dict[str, Any]]] = None,
                       texture_size: int = 1024) -> Dict[str, Any]:
    """UV-unwraps a vertex-colour mesh and bakes the colours to a texture.

    Decimates to the configured triangle budget FIRST — a splat bake carries
    hundreds of thousands of triangles, and unwrapping those splits every
    island seam and quadruples the file. After the step the mesh is a normal
    textured model — re-encodable, reducible, engine-usable. Size gate off:
    the texture ADDS bytes by design. The original is kept under ``raw/``
    like every refinement."""
    from app.core import config
    target = int(config.get("image_generation.blender_bake_vc_target_tris",
                            40000) or 0)
    return apply_script(path, "bake_vc",
                        {"texture_size": int(texture_size),
                         "target_tris": target},
                        validator=validator, require_smaller=False,
                        keep_original=bool(config.get(
                            "image_generation.blender_keep_original", True)))


def auto_lod_enabled() -> bool:
    """Whether a missing distance mesh is built without being asked — the
    "Build distance meshes on demand" switch; shared by every store."""
    from app.core import config
    return bool(config.get("image_generation.blender_auto_lod", True))


# How many distance meshes may be built in the BACKGROUND at the same time,
# across EVERY store. One payload can name dozens of subjects without a low
# mesh at once (a scene with forty props, a world map full of buildings), and
# each build is a full Blender process on the CPU of a machine that also
# renders images and runs the game. Two is a floor of progress, not a
# throughput setting: what does not get a slot is simply asked for again on
# the next payload build.
MAX_PARALLEL_LOD_BUILDS = 2
_lod_slots = threading.BoundedSemaphore(MAX_PARALLEL_LOD_BUILDS)


def take_lod_slot(wait_s: float = 0.0) -> bool:
    """One of the parallel Blender slots, or False when all are busy.

    ``wait_s`` > 0 waits that long for a slot instead of answering at once —
    for background jobs that have nowhere better to be (a landing model's
    surface bake, an improvements task); request threads keep the default 0,
    where False means the caller skips SILENTLY (there is nothing to report —
    the same demand comes back with the next payload).
    """
    if wait_s > 0:
        return _lod_slots.acquire(blocking=True, timeout=wait_s)
    return _lod_slots.acquire(blocking=False)


def free_lod_slot() -> None:
    """Hand a reserved slot back — always from a ``finally``."""
    try:
        _lod_slots.release()
    except ValueError:                                      # never released twice
        logger.debug("LOD slot released without being taken")


def build_static_lod(path: Path, ratio: float) -> Dict[str, Any]:
    """Reduces a static GLB to ``ratio`` of its triangles on the CPU.

    Returns ``{"ok", "blob", "tris", "tris_before", "error", "outcome",
    "log_tail"}`` — storage is the caller's, because every gallery names,
    sidecars and selects its files itself. The reduced mesh must pass the same
    validation as a freshly delivered static model or nothing is returned (the
    2.2 rule, unchanged; ``outcome`` ``REJECTED``, like a file that is no GLB).
    """
    import tempfile
    from app.blender import outcome as oc
    from app.blender import runner
    from app.core.model_validate import validate_static_glb
    out: Dict[str, Any] = {"ok": False, "blob": b"", "tris": None,
                           "tris_before": None, "error": "", "outcome": oc.REJECTED, "log_tail": ""}
    path = Path(path)
    if path.suffix.lower() != ".glb":
        out["error"] = f"LOD handles GLB, not {path.suffix}"
        return out
    with tempfile.TemporaryDirectory(prefix="av-lod-") as tmp:
        res = runner.run("lod", inputs={"model": path},
                         params={"ratios": [float(ratio)]}, out_dir=Path(tmp),
                         timeout_s=600)
        out["outcome"], out["log_tail"] = _outcome_of(res), res.get("log_tail") or ""
        if not res.get("ok") or not res.get("outputs"):
            if res.get("ok"):
                out["outcome"] = oc.CRASHED  # ran ok, declared no stage
            out["error"] = (unavailable_reason() or res.get("error")
                            or "no stage produced")
            return out
        stage = (res["data"].get("stages") or [{}])[0]
        blob = Path(next(iter(res["outputs"].values()))).read_bytes()
    verdict = validate_static_glb(blob)
    if not verdict.get("ok"):
        out["outcome"] = oc.REJECTED
        out["error"] = ("reduced mesh failed validation: "
                        + "; ".join(verdict.get("errors") or []))
        return out
    out.update(ok=True, blob=blob, tris=stage.get("tris"),
               tris_before=stage.get("tris_before"))
    return out


def decimate_to(path_in: Path, target_tris: int, out: Path, *,
                merge_vertices: bool = False,
                tris: Optional[int] = None) -> Dict[str, Any]:
    """Reduces the GLB ``path_in`` to about ``target_tris`` triangles and
    writes the result to ``out`` (UV seams kept, skin weights interpolated).

    ``merge_vertices``: weld the glTF's per-UV vertex split on import
    (``lod.py``) so a static mesh does not tear at its UV seams; off for
    skinned meshes (unchanged behaviour).

    The ratio is ``min(0.999, target / tris)`` with ``tris`` from
    ``measure_file``, or the caller's ``tris`` when given (no Blender start
    to count: a fit's publisher already knows its count from
    ``glb_mesh.static_arrays``, which equals ``measure``'s on every fit
    GLB) — a mesh already below the target still passes through
    Blender once, so every result has the same exporter behind it. The
    ``<stem>_lod<N>`` file of ``lod.py`` is moved to ``out`` (a temp folder
    beside ``out``, then one rename), never left next to it. No validation:
    the callers decide what a reduced mesh must satisfy (a garment is static,
    its fitted distance tier is skinned).

    Returns ``{"ok", "path", "tris_before", "tris", "ratio", "error",
    "outcome", "log_tail"}``; ``ok`` False leaves ``out`` untouched.
    ``outcome`` is that of the measuring or the reducing run (a measure that
    ran but named no count: ``CRASHED``); a file that is no GLB or a count of
    0 handed in is ``REJECTED``.
    """
    import os
    import tempfile
    from app.blender import outcome as oc
    from app.blender import runner
    path_in, out = Path(path_in), Path(out)
    res: Dict[str, Any] = {"ok": False, "path": "", "tris_before": None,
                           "tris": None, "ratio": None, "error": "", "outcome": oc.REJECTED, "log_tail": ""}
    if path_in.suffix.lower() != ".glb":
        res["error"] = f"decimation handles GLB, not {path_in.suffix}"
        return res
    if tris is None:
        measured = runner.run("measure", inputs={"model": path_in})
        res["outcome"], res["log_tail"] = _outcome_of(measured), measured.get("log_tail") or ""
        tris = int((measured.get("data") or {}).get("tris") or 0) if measured.get("ok") else 0
    tris = int(tris)
    if tris <= 0:
        if res["outcome"] == oc.OK:
            res["outcome"] = oc.CRASHED  # measured, but no triangle count
        res["error"] = unavailable_reason() or "could not measure the triangle count"
        return res
    ratio = min(0.999, float(target_tris) / tris)
    res.update(tris_before=tris, ratio=ratio)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".decimate-", dir=out.parent) as tmp:
        run = runner.run("lod", inputs={"model": path_in},
                         params={"ratios": [ratio], "keep_uvs": True,
                                 "merge_vertices": bool(merge_vertices)},
                         out_dir=Path(tmp), timeout_s=600)
        res["outcome"], res["log_tail"] = _outcome_of(run), run.get("log_tail") or ""
        if not run.get("ok") or not run.get("outputs"):
            if run.get("ok"):
                res["outcome"] = oc.CRASHED  # ran ok, declared no stage
            res["error"] = unavailable_reason() or run.get("error") or "no stage produced"
            return res
        stage = (run["data"].get("stages") or [{}])[0]
        os.replace(next(iter(run["outputs"].values())), out)
    res.update(ok=True, path=str(out), tris=stage.get("tris"))
    return res


def unavailable_reason() -> str:
    """Why measuring is not possible right now, "" when it is.

    Callers turn this into an HTTP error; keeping the wording here means the
    admin reads the same sentence wherever the stage is offered.
    """
    from app.blender import runner
    st = runner.status()
    if not st["enabled"]:
        return "blender refinement is disabled"
    if not st["executable"]:
        return "no blender executable found"
    return ""
