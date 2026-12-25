"""The per-item, world-scoped shoe source (plan
``docs/superpowers/plans/2026-11-10-footwear-rigid-shoes.md`` Task 4, spec
``docs/superpowers/specs/2026-11-10-footwear-rigid-shoes-design.md`` § 5.2,
§ 5.3, § 5.6): one source per item, whoever wears it.

``ssig`` = md5[:12] over the item image's sha256, ``FOOTWEAR_SOURCE_VERSION``
and the seed of a forced Regenerate (0 = never regenerated; the seed lives in
``<world>/footwear/<item>/current.json``).

Folder ``<world>/footwear/<item>/<ssig>/`` (``source_dir``):

- ``source`` -> ``upscaled.png``: the item image flattened on white; below
  ``MIN_SIDE`` through the routed ``upscale`` occasion (a failed upscale other
  than load / the media switch falls back to Lanczos, like the garment
  cut-out), topped up with Lanczos to ``MIN_SIDE`` when still smaller.
- ``empty`` -> ``empty.png``: one empty shoe in side view — always the routed
  image edit ``EDIT_OCCASION`` with the upscaled image as reference (one image
  job per item; the side view is part of what the edit makes, an item image
  is never used as it is), up to ``EMPTY_ATTEMPTS`` times — attempt n on the n-th entry of the occasion's chain
  (``routing.gate_attempts``; clamped to the last) with seed ``seed * 1000 + n``; every attempt keeps
  ``empty.try{n}.png/.json`` with its ``routing`` / ``attempt_entry`` meta.
- ``cutout`` -> ``cutout.png``: the BiRefNet-DIS cut-out of ``empty.png``
  (local, no hub job), cropped to a square around the shoe like the garment
  cut-out, Lanczos up to ``MIN_SIDE``.
- ``mesh`` -> ``raw.glb`` + ``prepared.glb``: the routed ``MESH_OCCASION``
  from the cut-out alone, decimated to ``TARGET_TRIS``; gates
  ``footwear_gates.MESH_GATES`` (``component_share``, ``mesh_iou``), two
  attempts like ``garment_mesh.generate``.
- ``insole`` -> ``insole.json``: ``footwear_insole.analyse`` of ``prepared.glb`` (CPU, no hub job),
  written whether or not it passes; gates ``footwear_insole.INSOLE_GATES`` (``insole_cover``,
  ``vamp_cover``, ``opening_share``) and ``SHAFT_GATES`` (``shaft_closed_share``, ``overknee``) — a refusal
  names ``INSOLE_REFUSED`` / ``SOLID_REFUSED`` / ``OPEN_REFUSED`` / ``OVERKNEE_REFUSED`` /
  ``SHAFT_OPEN_REFUSED``. A shaft the mesher capped (``shaft.cap_removed`` > 0, boots spec § 6.1) has the
  cap taken out of ``prepared.glb`` here (``footwear_insole.strip_cap``; ``raw.glb`` stays), the mesh is
  measured again without it and the count is kept in ``insole.json`` and the step record; the shaft's
  material is marked double-sided at the fit, not here. The insole always measures the MESH STEP's
  ``prepared.glb``: the mesh record keeps its ``prepared_sha256``, and a ``prepared.glb`` that differs from it —
  stripped by an earlier insole run, or written before the mesh record carried the hash — is re-made from
  ``raw.glb`` first by the mesh step's own decimation (``refine.decimate_to``, CPU, deterministic; the mesh
  gates are not run again: same raw, same mesh) and the hash recorded (``_restore_prepared``, INSOLE_VERSION 7,
  boots plan Ruling 15g: the version-5 cap rule had cut 169 faces out of a sneaker's tongue and 105 out of a
  pump's counter; the version-7 run brings them back). Without ``raw.glb`` the file is measured as it is.
  A HOLLOW platform sole refused for ``insole_cover`` (the mesher left the platform an open box: no footbed)
  gets its footbed added to ``prepared.glb`` at the platform's top shelf (``footwear_insole.footbed_fill``,
  INSOLE_VERSION 12) — only when the filled mesh passes every insole gate; ``insole.json`` keeps
  ``footbed {added_faces, stations, heel_h_m, toe_h_m}``.
  A FLAT solid mesh (no hollow cavity, no insole surface) still refused with ``INSOLE_REFUSED``,
  ``SOLID_REFUSED`` or ``STRAPLESS_REFUSED`` falls back to ``footwear_insole.analyse_solid_arrays`` on the
  original mesh (with shaft cap removal when capped, INSOLE_VERSION 15) — only when the underside is flat and
  every closed gate passes; ``insole.json`` keeps ``solid {stack_m, underside_rise_m}`` and the step record
  ``solid: True``.

``record.json`` = ``{steps: {step: {accepted, gates, backend, routing,
created_at, ...}}}``. A step that is not accepted names why in ``failure``:
``gate`` (its gates refused the result), ``backend`` (the backend failed —
``error`` is the first real cause from the exception chain, the backend's own
words, never the follow-up "no backend available … (cooling down)" of the
routing re-run) or ``load`` (busy / the media switch: retry later). A step whose record is accepted and whose output exists
is done and is not run again unless ``force``; running a step drops its own
and every later step's outputs first. The item image itself is only ever
read (anti-goal: it never changes).
"""
import hashlib
import io
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core import variant_base, write_gate
from app.core.log import get_logger

logger = get_logger("footwear_source")

#: Bumped when the source steps change what they produce (part of ``ssig``).
#: 2 (Task 21 fix round, 2026-11-11): an ``empty`` step recorded under the
#: pre-5ffbe762 rule — the item image accepted as the empty shoe
#: (``skipped``, "already empty") — is invalid: the edit always runs since
#: that fix, and a source whose ``empty`` was skipped fed the mesher a 3/4
#: view (every mesh of it failed the side-silhouette gate). The new ssig
#: makes those folders unreachable; the GC removes them as usual.
FOOTWEAR_SOURCE_VERSION = 2
#: Long side below which the item image goes through the upscale occasion.
MIN_SIDE = 1024
#: Image-edit attempts of the ``empty`` step before it is refused.
EMPTY_ATTEMPTS = 2
#: Mesher attempts of the ``mesh`` step before it is refused (``garment_mesh.MAX_ATTEMPTS``). A176: ONE — a mesh
#: is a long hub job; a gate refusal stops with the offer (Regenerate mesh / accept), never a silent second job.
MESH_ATTEMPTS = 1
EDIT_OCCASION = "footwear_empty"
MESH_OCCASION = "mesh_footwear"
USE_CASE = "footwear_source"
#: Decimation target of the prepared shoe mesh (the shoe's share of a figure).
#: 60 000 since the P3 acceptance (Task 21, 2026-11-11): measured on the real
#: Business Heels delivery (UniForge, 98 507 tris; insole_cover 0.864 raw),
#: the 30 000 target with the seam merge collapsed the cavity — the prepared
#: mesh read insole_cover 0.18 / 0.30 (two deliveries) and its side IoU
#: dropped 0.782 → 0.732 — while 60 000 keeps it (0.890, IoU 0.778); 30 000
#: without the merge: 0.570. A pump's thin shell needs the triangles.
TARGET_TRIS = 60000
#: What the mesher is asked for.
FACE_NUM = 100000
#: The edit instruction. The exclusion clause comes LAST: the composer's negation guard moves only that clause
#: (``foot``, ``leg``) into the negative prompt and keeps the instruction before it positive.
EMPTY_PROMPT = ("the same shoe as in <ref 1>, alone and empty, seen exactly from the side, toe pointing to the left, "
                "plain white background, no foot or leg")
ITEM_STEPS: Tuple[str, ...] = ("source", "empty", "cutout", "mesh", "insole")
#: Square crop around the shoe in the cut-out (``garment_images.CUTOUT_PAD``).
CUTOUT_PAD = 1.15
#: Alpha above which a cut-out pixel counts for the crop box (``garment_images.CUTOUT_ALPHA_MIN``).
CUTOUT_ALPHA_MIN = 16

#: The outputs of each step; the first one decides whether the step is done.
_STEP_FILES: Dict[str, Tuple[str, ...]] = {
    "source": ("upscaled.png",),
    "empty": ("empty.png",),
    "cutout": ("cutout.png",),
    "mesh": ("prepared.glb", "raw.glb"),
    "insole": ("insole.json",),
}
_SSIG_RE = re.compile(r"^[0-9a-f]{12}$")
_RECORD = "record.json"
_CURRENT = "current.json"


#: ``failure`` of a step record that is not accepted.
GATE, BACKEND, LOAD = "gate", "backend", "load"


class StepRefused(RuntimeError):
    """A step's gates refused its result (or an attempt failed outright);
    ``gates`` and ``failure`` (``GATE`` / ``BACKEND`` / ``LOAD``) ride along
    into ``run_source``'s answer."""

    def __init__(self, error: str, gates: Dict[str, Any], failure: str = GATE):
        super().__init__(error)
        self.gates = gates
        self.failure = failure


def _chain(e: BaseException) -> List[BaseException]:
    """``e`` and its causes, outermost first (``__cause__``, else the context
    unless suppressed)."""
    out: List[BaseException] = []
    cur: Optional[BaseException] = e
    while cur is not None and all(cur is not seen for seen in out):
        out.append(cur)
        cur = cur.__cause__ or (None if cur.__suppress_context__ else cur.__context__)
    return out


def failure_of(e: BaseException) -> Tuple[str, str]:
    """``(kind, text)`` of a failed attempt. ``kind`` = ``LOAD`` for load or
    the media switch anywhere in the chain (``BackendBusyError`` /
    ``MediaGenerationDisabled``) or a retryable run outcome the chain carries
    (``app.blender.outcome.of_exception``: a Blender timeout / interruption /
    Blender unavailable, a call the refit pool ended) — retry later — else
    ``BACKEND``. ``text`` = the first ``BackendFailedError`` of the chain — the
    backend's own words ("<backend>: <cause>") — so a routing re-run that ends
    in ``NoRouteError`` ("… (cooling down)") reports what really failed;
    without one the exception's own text."""
    from app.blender import outcome as oc
    from app.imagegen.base import BackendBusyError, BackendFailedError, MediaGenerationDisabled
    chain = _chain(e)
    load = any(isinstance(x, (BackendBusyError, MediaGenerationDisabled)) for x in chain)
    kind = LOAD if load or oc.is_retryable(oc.of_exception(e)) else BACKEND
    failed = next((x for x in chain if isinstance(x, BackendFailedError)), None)
    text = str(failed if failed is not None else e) or type(e).__name__
    return kind, text


# --- signature --------------------------------------------------------------------------------------------------------

def _md5(payload: Dict[str, Any]) -> str:
    digest = hashlib.md5(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8"))
    return digest.hexdigest()[:12]


def _item_image(item_id: str) -> Optional[Path]:
    from app.models.inventory import get_item_image_path
    path = get_item_image_path(item_id)
    return Path(path) if path else None


def item_image_sha256(item_id: str) -> str:
    """sha256 of the item's image file, "" without one."""
    from app.core.base_body import file_sha256
    return file_sha256(_item_image(item_id))


def ssig_for(item_id: str, seed: int) -> str:
    """md5[:12] over ``{image, version, seed}`` (module docstring)."""
    return _md5({"image": item_image_sha256(item_id), "version": FOOTWEAR_SOURCE_VERSION, "seed": int(seed)})


# --- store ------------------------------------------------------------------------------------------------------------

def root() -> Path:
    """``<world>/footwear``."""
    from app.core import paths
    return paths.get_storage_dir() / "footwear"


def item_dir(item_id: str) -> Path:
    """``<world>/footwear/<item>``; ValueError for an id that is no safe item
    id or would leave ``root()``. Never creates the folder."""
    from app.models.inventory import safe_item_id
    iid = safe_item_id(item_id)
    if not iid:
        raise ValueError(f"invalid item id {str(item_id)[:80]!r}")
    base = root().resolve()
    path = (base / iid).resolve()
    if path.parent != base:
        raise ValueError(f"item folder outside the footwear store: {iid!r}")
    return root() / iid


def current(item_id: str) -> Dict[str, Any]:
    """``{ssig, seed}`` of the item's current source: the seed from
    ``current.json`` (0 without one), the ssig computed from it and the
    item image as it is NOW (a new item image is a new source)."""
    from app.core.garment_store import read_record
    raw = read_record(item_dir(item_id) / _CURRENT).get("seed", 0)
    try:
        seed = max(0, int(raw))
    except (TypeError, ValueError):
        seed = 0
    return {"ssig": ssig_for(item_id, seed), "seed": seed}


def current_ssig(item_id: str) -> str:
    return current(item_id)["ssig"]


def source_dir(item_id: str, ssig: str) -> Path:
    if not _SSIG_RE.match(str(ssig or "")):
        raise ValueError(f"invalid shoe source signature {str(ssig)[:40]!r}")
    return item_dir(item_id) / ssig


def _read(d: Path) -> Dict[str, Any]:
    from app.core.garment_store import read_record
    rec = read_record(d / _RECORD)
    if not isinstance(rec.get("steps"), dict):
        rec["steps"] = {}
    return rec


def step_record(item_id: str, ssig: str, step: str) -> Dict[str, Any]:
    """The record entry of ``step`` under ``ssig``, {} without one."""
    entry = _read(source_dir(item_id, ssig))["steps"].get(step)
    return entry if isinstance(entry, dict) else {}


def refused_step(item_id: str, ssig: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The first item step of the CURRENT source (``ssig`` None = ``current_ssig``)
    whose last run was refused or failed — ``{ssig, step, error, failure}`` —
    or None. ``LOAD`` failures (busy / the media switch) do not count: they
    retry. What an AUTOMATIC trigger (equip, a Build, any
    ``garments.run_queued`` / ``enqueue_garment`` path) honours for every
    wearer alike — the source is one per item — so a refused mesh is never
    meshed again until an explicit Run / Regenerate from the Wardrobe
    (``garments.cached_failure``; Task 21 fix round: the clone re-spent two
    mesher jobs on a refused cut-out through a run the equip had queued)."""
    try:
        sig = ssig or current_ssig(item_id)
        steps = _read(source_dir(item_id, sig))["steps"]
    except (ValueError, OSError):
        return None
    for step in ITEM_STEPS:
        entry = steps.get(step)
        if not isinstance(entry, dict) or entry.get("accepted") is not False:
            continue
        failure = str(entry.get("failure") or GATE)
        if failure == LOAD:
            continue
        error = str(entry.get("error") or "")
        if not error:
            reasons = (entry.get("gates") or {}).get("reasons") if isinstance(entry.get("gates"), dict) else None
            error = "; ".join(str(r) for r in reasons) if reasons else f"{step} refused"
        return {"ssig": sig, "step": step, "error": error, "failure": failure}
    return None


def state_token(item_id: str) -> str:
    """md5[:12] over the item's CURRENT ssig and every step record of that source — what a failure of a wearer's
    chain was recorded on (``garments.cached_failure``): any change of the source since (a step run again, measured
    under a new analysis version, accepted or un-accepted by the user, a new source) gives another token."""
    ssig = current_ssig(item_id)
    return _md5({"ssig": ssig, "steps": _read(source_dir(item_id, ssig))["steps"]})


def stale_record(step: str, record: Dict[str, Any]) -> bool:
    """A record measured by an older version of its step's analysis: an insole of another
    ``footwear_insole.INSOLE_VERSION`` (the other steps carry no analysis version)."""
    from app.core.footwear_insole import INSOLE_VERSION
    return step == "insole" and bool(record) and record.get("version") != INSOLE_VERSION


def step_done(item_id: str, ssig: str, step: str) -> bool:
    """Accepted record AND its output on disk."""
    if step not in _STEP_FILES:
        return False
    return (step_record(item_id, ssig, step).get("accepted") is True
            and (source_dir(item_id, ssig) / _STEP_FILES[step][0]).is_file())


# The source is a build folder: each write of it waits at the write gate, the steps themselves (jobs, Blender) do not.

@write_gate.writing()
def _write_record(path: Path, record: Dict[str, Any]) -> None:
    from app.core.garment_store import write_record
    write_record(path, record)


@write_gate.writing()
def _move(source: Path, target: Path) -> None:
    os.replace(source, target)


@write_gate.writing()
def _copy(source: Path, target: Path) -> None:
    shutil.copyfile(source, target)


@write_gate.writing()
def _set_step(d: Path, step: str, entry: Dict[str, Any]) -> None:
    rec = _read(d)
    rec["steps"][step] = entry
    _write_record(d / _RECORD, rec)


@write_gate.writing()
def _drop_from(d: Path, step: str) -> None:
    """Remove ``step`` and every later step: outputs, edit tries, records."""
    later = ITEM_STEPS[ITEM_STEPS.index(step):]
    for s in later:
        for name in _STEP_FILES[s]:
            (d / name).unlink(missing_ok=True)
        if s == "empty" and d.is_dir():
            for p in d.glob("empty.try*"):
                p.unlink(missing_ok=True)
    rec = _read(d)
    if any(s in rec["steps"] for s in later):
        for s in later:
            rec["steps"].pop(s, None)
        _write_record(d / _RECORD, rec)


def _entry(*, accepted: bool, gates: Dict[str, Any], backend: str = "", routing: Optional[Dict[str, Any]] = None,
           **extra: Any) -> Dict[str, Any]:
    from app.core.timeutils import utc_now_iso
    return {"accepted": bool(accepted), "gates": gates, "backend": backend or "", "routing": routing or {},
            "created_at": utc_now_iso(), **extra}


@write_gate.writing()
def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _png(im) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


# --- images -----------------------------------------------------------------------------------------------------------

def _flatten(im):
    """RGB on white (item images are RGBA with a transparent black background)."""
    from PIL import Image
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        out = Image.new("RGB", rgba.size, (255, 255, 255))
        out.paste(rgba.convert("RGB"), mask=rgba.getchannel("A"))
        return out
    return im.convert("RGB")


def _lanczos_to(im, side: int):
    """``im`` scaled so its long side is ``side`` (aspect kept)."""
    from PIL import Image
    scale = side / max(im.size)
    return im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.Resampling.LANCZOS)


def _matte(data: bytes):
    """The BiRefNet-DIS matte of ``data`` as a uint8 H x W array at the image's size."""
    import numpy as np
    from PIL import Image
    from app.models.character import MESH_INPUT_REMBG_MODEL, run_rembg
    with Image.open(io.BytesIO(data)) as im:
        size = im.size
    with Image.open(io.BytesIO(run_rembg(data, MESH_INPUT_REMBG_MODEL, only_mask=True))) as m:
        mask = m.convert("L")
        if mask.size != size:
            mask = mask.resize(size, Image.Resampling.BILINEAR)
        return np.asarray(mask, dtype=np.uint8)


# --- steps ------------------------------------------------------------------------------------------------------------

def _step_source(iid: str, ssig: str, seed: int, d: Path) -> None:
    from PIL import Image
    from app.core.base_body import file_sha256
    from app.imagegen.base import BackendBusyError, MediaGenerationDisabled
    path = _item_image(iid)
    if path is None or not path.is_file():
        raise FileNotFoundError(f"item {iid!r} has no image")
    data = path.read_bytes()            # read only: the item image never changes
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        image = _flatten(im)
    size = list(image.size)
    backend, routing, extra = "", {}, {}
    if max(image.size) >= MIN_SIDE:
        upscale: Dict[str, Any] = {"status": "not_needed"}
    else:
        from app.imagegen.service import get_image_service
        try:
            result = get_image_service().upscale_image(_png(image), character_name="")
        except (BackendBusyError, MediaGenerationDisabled):
            raise                         # load / switched off: the step runs again later
        except Exception as e:  # noqa: BLE001 — Lanczos alone is the documented fallback (garment cut-out)
            reason = failure_of(e)[1]
            logger.warning("Shoe source %s: upscale failed, Lanczos only: %s", iid, reason)
            upscale = {"status": "lanczos", "reason": reason}
        else:
            with Image.open(io.BytesIO(result["bytes"])) as up:
                image = up.convert("RGB")
            upscale = {k: v for k, v in result.items() if k not in ("bytes", "routing", "fallback_from")}
            backend, routing = str(result.get("backend") or ""), result.get("routing") or {}
            if result.get("fallback_from"):
                extra["fallback_from"] = result["fallback_from"]
        if max(image.size) < MIN_SIDE:
            image = _lanczos_to(image, MIN_SIDE)
            upscale["topped_up_to"] = list(image.size)
    _write_bytes(d / "upscaled.png", _png(image))
    _set_step(d, "source", _entry(accepted=True, gates={}, backend=backend, routing=routing, upscale=upscale,
                                  item_sha256=file_sha256(path), item_size=size, size=list(image.size), **extra))
    logger.info("Shoe source %s/%s: source %s -> %s (%s)", iid, ssig, size, list(image.size), upscale["status"])


def _edit(iid: str, upscaled: Path, seed: int, attempt: int):
    """One routed edit of the upscaled item image -> ``(png bytes, backend, route)``."""
    from app.core.prompt_compose import compose
    from app.imagegen import routing as _routing
    from app.imagegen.service import get_image_service
    svc = get_image_service()

    def _render(b):
        composed = compose(use_case=USE_CASE, subject=EMPTY_PROMPT, backend=b)
        for warning in composed.warnings:
            logger.info("Prompt composer (%s): %s", USE_CASE, warning)
        params: Dict[str, Any] = {"seed": seed * 1000 + attempt,
                                  "reference_images": {"input_reference_image_1": str(upscaled)}}
        log_meta = {"agent_name": f"Footwear {iid}", "original_prompt": EMPTY_PROMPT, "auto_enhance": False,
                    "compose": composed.meta}

        def _op(bb):
            # Every backend through its GPU channel: never two generations on one backend at once.
            return svc.run_on_backend_channel(
                bb, lambda: bb.generate(composed.prompt, composed.negative, params, log_meta=log_meta),
                task_type="footwear_empty", agent_name="system", label=f"Empty shoe: {iid}")
        return svc.run_on_backend(b, op=_op)

    (images, used), route = _routing.run_routed(EDIT_OCCASION, _render, has_ref=True, pool=svc.pool)
    if not isinstance(images, (list, tuple)) or not images or not isinstance(images[0], (bytes, bytearray)):
        raise RuntimeError("the empty-shoe edit delivered no image")
    from PIL import Image
    with Image.open(io.BytesIO(bytes(images[0]))) as im:
        im.load()
        data = _png(_flatten(im))
    return data, used, route


def _step_empty(iid: str, ssig: str, seed: int, d: Path) -> None:
    from app.core.footwear_gates import empty_gate
    from app.imagegen.routing import gate_attempts, route_meta
    upscaled = d / "upscaled.png"
    if not upscaled.is_file():
        raise FileNotFoundError("the upscaled item image is missing — run the source step first")
    item_matte = _matte(upscaled.read_bytes())

    attempts: List[Dict[str, Any]] = []
    # Attempt 2 after a gate refusal runs on the chain's SECOND entry (``gate_attempts``; a one-entry chain clamps it
    # onto the same backend, where the seed already differs: ``seed * 1000 + attempt``).
    for attempt in gate_attempts(EMPTY_ATTEMPTS):
        try:
            data, used, route = _edit(iid, upscaled, seed, attempt)
        except Exception as e:  # noqa: BLE001 — recorded with the attempts before it, the step fails
            failure, error = failure_of(e)
            attempts.append({"attempt": attempt, "ok": False, "failure": failure, "error": error})
            _set_step(d, "empty", _entry(accepted=False, gates=attempts[-2]["gates"] if len(attempts) > 1 else {},
                                         attempts=attempts, failure=failure, error=error))
            raise StepRefused(f"empty-shoe edit failed: {error}", {"attempts": attempts}, failure) from e
        try_png = d / f"empty.try{attempt}.png"
        _write_bytes(try_png, data)
        gates = empty_gate(_matte(data), item_matte=item_matte)
        entry = {"attempt": attempt, "ok": bool(gates["ok"]), "gates": gates, "seed": seed * 1000 + attempt,
                 "backend": getattr(used, "name", ""), **route_meta(route)}
        _write_record(try_png.with_suffix(".json"), entry)
        attempts.append(entry)
        logger.info("Shoe source %s/%s: empty attempt %d %s %s", iid, ssig, attempt,
                    "accepted" if gates["ok"] else "refused", "; ".join(gates["reasons"]))
        if gates["ok"]:
            _copy(try_png, d / "empty.png")
            _set_step(d, "empty", _entry(accepted=True, gates=gates, backend=entry["backend"],
                                         routing=entry.get("routing"), attempts=attempts,
                                         **({"fallback_from": entry["fallback_from"]}
                                            if entry.get("fallback_from") else {})))
            return
    last = attempts[-1]
    _set_step(d, "empty", _entry(accepted=False, gates=last["gates"], backend=last["backend"],
                                 routing=last.get("routing"), attempts=attempts, failure=GATE))
    reasons = "; ".join(f"attempt {a['attempt']}: " + ", ".join(a["gates"]["reasons"]) for a in attempts)
    raise StepRefused(f"empty shoe refused after {len(attempts)} attempts ({reasons})", last["gates"])


def _step_cutout(iid: str, ssig: str, seed: int, d: Path) -> None:
    from PIL import Image
    from app.models.character import MESH_INPUT_REMBG_MODEL, run_rembg
    empty = d / "empty.png"
    if not empty.is_file():
        raise FileNotFoundError("the empty-shoe image is missing — run the empty step first")
    with Image.open(io.BytesIO(run_rembg(empty.read_bytes(), MESH_INPUT_REMBG_MODEL))) as im:
        cut = im.convert("RGBA")
    box = cut.getchannel("A").point(lambda v: 255 if v > CUTOUT_ALPHA_MIN else 0).getbbox()
    if box is None:
        raise ValueError("no shoe found in the empty-shoe image")
    x0, y0, x1, y1 = box
    side = int(CUTOUT_PAD * max(x1 - x0, y1 - y0))
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    out = cut.crop((cx - side // 2, cy - side // 2, cx - side // 2 + side, cy - side // 2 + side))
    if side < MIN_SIDE:
        out = out.resize((MIN_SIDE, MIN_SIDE), Image.Resampling.LANCZOS)
    _write_bytes(d / "cutout.png", _png(out))
    _set_step(d, "cutout", _entry(accepted=True, gates={}, model=MESH_INPUT_REMBG_MODEL, bbox=[x0, y0, x1, y1],
                                  side=side, size=list(out.size)))


def _mesh_attempt(iid: str, cutout: Path, raw: Path, candidate: Path, alpha, attempt: int) -> Dict[str, Any]:
    """One fresh mesher call + decimation + gates; the attempt's record. Raises when
    the generation or the decimation fails."""
    from app.core import mesh_pick
    from app.imagegen.service import get_image_service
    res = get_image_service().generate_mesh(
        source_image_path=str(cutout), output_path=str(raw), occasion=MESH_OCCASION,
        backend_glob=mesh_pick.current(),
        mesh_name=f"footwear-{iid}", face_num=FACE_NUM, material="dielectric", alpha="opaque")
    if not res.get("ok"):
        raise RuntimeError(f"shoe mesh generation failed: {res.get('error') or 'unknown error'}")
    delivered = Path(str(res.get("path") or ""))
    if delivered.suffix.lower() != ".glb" or not delivered.is_file():
        raise RuntimeError(f"shoe mesh generation delivered no GLB ({delivered.name or 'nothing'})")
    if delivered != raw:
        _move(delivered, raw)
    return _prepare_mesh(raw, candidate, alpha, attempt, res)


def _prepare_mesh(raw: Path, candidate: Path, alpha, attempt: int, res: Dict[str, Any]) -> Dict[str, Any]:
    """Decimation + gates of a delivered raw shoe mesh — the half of an attempt after the generation, shared
    by a fresh attempt and a collected job (``collect_mesh_job``). Raises when the decimation fails."""
    from app.blender import refine
    from app.core import glb_mesh
    from app.core.footwear_gates import check_gates, component_shares, mesh_gates, side_silhouette, silhouette_iou
    dec = refine.decimate_to(raw, TARGET_TRIS, candidate, merge_vertices=True)
    if not dec.get("ok"):
        from app.blender import outcome as oc
        raise oc.RunFailed(f"shoe mesh decimation failed: {dec.get('error') or 'unknown error'}",
                           dec.get("outcome") or oc.CRASHED, dec.get("log_tail") or "")
    positions, faces = glb_mesh.static_arrays(candidate.read_bytes())[:2]
    largest, enclosed = component_shares(positions, faces)
    iou = silhouette_iou(side_silhouette(positions, faces), alpha >= 128)
    ok, reasons = check_gates({"component_share": enclosed, "mesh_iou": iou}, mesh_gates())
    return {"attempt": attempt, "ok": ok,
            "gates": {"ok": ok, "reasons": reasons, "component_share": enclosed, "largest_share": largest,
                      "mesh_iou": iou},
            "backend": res.get("backend", ""), "routing": res.get("routing") or {},
            **({"fallback_from": res["fallback_from"]} if res.get("fallback_from") else {}),
            "tris_raw": dec.get("tris_before"), "tris_prepared": dec.get("tris"), "ratio": dec.get("ratio")}


def _cutout_alpha(cutout: Path):
    """The cut-out's alpha as a uint8 array (the mesh_iou gate's reference)."""
    import numpy as np
    from PIL import Image
    with Image.open(cutout) as im:
        return np.asarray(im.convert("RGBA").getchannel("A"), dtype=np.uint8)


def _mesh_record(last: Dict[str, Any], attempts: List[Dict[str, Any]], accepted: bool, **extra: Any) -> Dict[str, Any]:
    """The ``mesh`` step record; the numbers are those of ``last`` (a gated attempt, or {})."""
    return _entry(accepted=accepted, gates=last.get("gates") or {}, backend=last.get("backend", ""),
                  routing=last.get("routing"), attempts=attempts, target_tris=TARGET_TRIS, face_num=FACE_NUM,
                  tris_raw=last.get("tris_raw"), tris_prepared=last.get("tris_prepared"),
                  **({"fallback_from": last["fallback_from"]} if last.get("fallback_from") else {}), **extra)


def _step_mesh(iid: str, ssig: str, seed: int, d: Path) -> None:
    cutout = d / "cutout.png"
    if not cutout.is_file():
        raise FileNotFoundError("the shoe cut-out is missing — run the cutout step first")
    alpha = _cutout_alpha(cutout)
    raw, prepared = d / "raw.glb", d / "prepared.glb"
    # Decimated here first and renamed onto ``prepared`` only once accepted.
    candidate = d / ".prepared.candidate.glb"
    attempts: List[Dict[str, Any]] = []

    def _record(last: Dict[str, Any], accepted: bool, **extra: Any) -> Dict[str, Any]:
        return _mesh_record(last, attempts, accepted, **extra)
    try:
        for attempt in range(1, MESH_ATTEMPTS + 1):
            try:
                entry = _mesh_attempt(iid, cutout, raw, candidate, alpha, attempt)
            except Exception as e:  # noqa: BLE001 — recorded with the attempts before it, the step fails
                failure, error = failure_of(e)
                attempts.append({"attempt": attempt, "ok": False, "failure": failure, "error": error})
                gated = [a for a in attempts if "gates" in a]
                _set_step(d, "mesh", _record(gated[-1] if gated else {}, False, failure=failure, error=error))
                raise StepRefused(f"shoe mesh failed: {error}", {"attempts": attempts}, failure) from e
            attempts.append(entry)
            logger.info("Shoe source %s/%s: mesh attempt %d %s (component %.4f, iou %.4f)", iid, ssig, attempt,
                        "accepted" if entry["ok"] else "refused", entry["gates"]["component_share"],
                        entry["gates"]["mesh_iou"])
            if entry["ok"]:
                break
        last = attempts[-1]
        if last["ok"]:
            _move(candidate, prepared)
            _set_step(d, "mesh", _record(last, True, prepared_sha256=_sha256(prepared)))
            return
        _set_step(d, "mesh", _record(last, False, failure=GATE))
        reasons = "; ".join(f"attempt {a['attempt']}: " + ", ".join(a["gates"]["reasons"]) for a in attempts)
        raise StepRefused(f"shoe mesh refused after {len(attempts)} attempts ({reasons})", last["gates"])
    finally:
        candidate.unlink(missing_ok=True)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _restore_prepared(iid: str, ssig: str, d: Path) -> bool:
    """``prepared.glb`` as the mesh step made it (module docstring, INSOLE_VERSION 7): when it differs from the
    mesh record's ``prepared_sha256`` (or the record has none) and ``raw.glb`` exists, it is decimated again from
    ``raw.glb`` exactly as ``_prepare_mesh`` does and the hash goes into the mesh record. True when it was
    re-made. A failed decimation raises (the insole step fails, the file is untouched)."""
    prepared, raw = d / "prepared.glb", d / "raw.glb"
    mesh = _read(d)["steps"].get("mesh")
    mesh = mesh if isinstance(mesh, dict) else {}
    if mesh.get("prepared_sha256") == _sha256(prepared):
        return False
    if not raw.is_file():
        logger.warning("Shoe source %s/%s: prepared.glb differs from the mesh step's and raw.glb is missing — "
                       "measured as it is", iid, ssig)
        return False
    from app.blender import refine
    candidate = d / ".prepared.candidate.glb"
    try:
        dec = refine.decimate_to(raw, TARGET_TRIS, candidate, merge_vertices=True)
        if not dec.get("ok"):
            from app.blender import outcome as oc
            raise oc.RunFailed(f"shoe mesh decimation failed: {dec.get('error') or 'unknown error'}",
                               dec.get("outcome") or oc.CRASHED, dec.get("log_tail") or "")
        _move(candidate, prepared)
    finally:
        candidate.unlink(missing_ok=True)
    _set_step(d, "mesh", {**mesh, "prepared_sha256": _sha256(prepared), "tris_prepared": dec.get("tris"),
                          "prepared_restored_at": _entry(accepted=True, gates={})["created_at"]})
    logger.info("Shoe source %s/%s: prepared.glb re-made from raw.glb (%s tris)", iid, ssig, dec.get("tris"))
    return True


def _strip_cap_of(prepared: Path) -> Tuple[Dict[str, Any], int, Optional[bytes], Any, Any]:
    """The insole analysis of ``prepared`` with a mesher cap taken off the shaft (``footwear_insole.cap_faces``),
    for a hollow platform sole refused for ``insole_cover`` its footbed added (``footwear_insole.footbed_fill``,
    INSOLE_VERSION 12 — kept only when the analysis of the filled mesh passes; the face count in
    ``footbed.added_faces``), and when still refused with ``INSOLE_REFUSED`` / ``SOLID_REFUSED`` /
    ``STRAPLESS_REFUSED`` the flat-underside solid fallback (``footwear_insole.analyse_solid_arrays``,
    INSOLE_VERSION 15, on the original arrays with the same shaft-cap strip — kept only when its gates pass):
    ``(analysis, removed cap faces, changed GLB bytes or None, positions, faces)`` — the analysis and arrays are
    the changed mesh's when something changed, else the file's own. Writes nothing."""
    import numpy as np
    from app.core import footwear_insole, glb_mesh
    positions, faces, uvs, image, mime, material = glb_mesh.static_arrays(prepared.read_bytes())
    P0 = P = np.asarray(positions, np.float64).reshape(-1, 3)
    F0 = F = np.asarray(faces, np.int64).reshape(-1, 3)
    U0 = U = np.asarray(uvs, np.float64).reshape(-1, 2)
    res = footwear_insole.analyse_arrays(P, F)
    cap = footwear_insole.cap_faces(P, F, res)
    removed = int(cap.sum())
    changed = False
    if removed:
        used, inverse = np.unique(F[~cap].reshape(-1), return_inverse=True)
        P, F, U = P[used], inverse.reshape(-1, 3), U[used]
        res = footwear_insole.analyse_arrays(P, F)
        res["shaft"]["cap_removed"] = removed
        changed = True
    failed = {r.split(" ")[0] for r in res["gates"].get("reasons") or []}
    if not res["gates"]["ok"] and "insole_cover" in failed:
        bed = footwear_insole.footbed_fill(P, F)
        if bed is not None:
            from scipy.spatial import cKDTree
            P2 = np.concatenate([P, bed["positions"]])
            F2 = np.concatenate([F, bed["faces"] + len(P)])
            # the footbed takes the texture of the nearest point of the shoe (it lies inside, under the foot)
            U2 = np.concatenate([U, U[cKDTree(P).query(bed["positions"])[1]]])
            filled = footwear_insole.analyse_arrays(P2, F2)
            if filled["gates"]["ok"]:
                filled["shaft"]["cap_removed"] = removed
                k = float(filled["nominal"]["k"] or 0.0)
                filled["footbed"] = {"added_faces": int(len(bed["faces"])), "stations": int(bed["stations"]),
                                     "heel_h_m": bed["heel_h_raw"] * k, "toe_h_m": bed["toe_h_raw"] * k}
                res, P, F, U, changed = filled, P2, F2, U2, True
    solid_refusals = (footwear_insole.INSOLE_REFUSED, footwear_insole.SOLID_REFUSED,
                      footwear_insole.STRAPLESS_REFUSED)
    if not res["gates"]["ok"] and res["gates"].get("refusal") in solid_refusals:
        solid = footwear_insole.analyse_solid_arrays(P0, F0)
        if solid is not None:
            Ps, Fs, Us = P0, F0, U0
            solid_cap = footwear_insole.cap_faces(Ps, Fs, solid)
            solid_removed = int(solid_cap.sum())
            if solid_removed:
                used, inverse = np.unique(Fs[~solid_cap].reshape(-1), return_inverse=True)
                Ps, Fs, Us = Ps[used], inverse.reshape(-1, 3), Us[used]
                solid = footwear_insole.analyse_solid_arrays(Ps, Fs)
                if solid is not None:
                    solid["shaft"]["cap_removed"] = solid_removed
            if solid is not None and solid["gates"]["ok"]:
                res, P, F, U, removed, changed = solid, Ps, Fs, Us, solid_removed, bool(solid_removed)
    if not changed:
        return res, 0, None, positions, faces
    blob = glb_mesh.static_glb(P, F, U, image=image, mime=mime, material=material)
    return res, removed, blob, P, F


def _step_insole(iid: str, ssig: str, seed: int, d: Path) -> None:
    from app.core import footwear_insole
    prepared = d / "prepared.glb"
    if not prepared.is_file():
        raise FileNotFoundError("the prepared shoe mesh is missing — run the mesh step first")
    restored = _restore_prepared(iid, ssig, d)
    res, removed, stripped, positions, faces = _strip_cap_of(prepared)
    cap_pending = 0
    if stripped is not None:
        if res["gates"]["ok"]:
            # A mesher cap on the shaft / the footbed of a hollow platform sole: prepared.glb goes on changed (the
            # fit and the viewer read this file; raw.glb keeps the delivery), measured again as it is served.
            _write_bytes(prepared, stripped)
            if removed:
                logger.info("Shoe source %s/%s: shaft cap of %d faces removed from prepared.glb", iid, ssig, removed)
            if res.get("footbed"):
                logger.info("Shoe source %s/%s: hollow platform sole — footbed of %d faces added to prepared.glb",
                            iid, ssig, res["footbed"]["added_faces"])
        else:
            # 2026-11-25: the cap is cut only after the analysis passes — a refused shoe keeps prepared.glb as the
            # mesh step made it; "Accept anyway" (``accept_step``) cuts the cap then, so the file matches insole.json
            cap_pending = removed
            res["shaft"]["cap_pending"] = True
    # the mesh against its own image (INSOLE_VERSION 8): the fit names the mesh as the defect only when it is not the
    # shoe the image shows (footwear_gates.image_agreement, footwear_fit.too_flat_reason)
    cutout = d / "cutout.png"
    if cutout.is_file():
        from app.core.footwear_gates import image_agreement
        res["image"] = image_agreement(positions, faces, _cutout_alpha(cutout),
                                       toe_first=bool(res["frame"]["flipped"]))
    gates = res["gates"]
    # Written refused too: the Wardrobe row shows what the analysis found.
    _write_record(d / "insole.json", res)
    shaft = res.get("shaft") or {}
    _set_step(d, "insole", _entry(accepted=bool(gates["ok"]), gates=gates, version=footwear_insole.INSOLE_VERSION,
                                  nominal=res["nominal"], shaft_class=shaft.get("class"),
                                  shoe_kind=res.get("kind") or "closed",
                                  cap_removed=0 if cap_pending else int(shaft.get("cap_removed") or 0),
                                  prepared_restored=restored,
                                  **({"solid": True} if res.get("solid") else {}),
                                  **({"cap_pending": cap_pending} if cap_pending else {}),
                                  **({} if gates["ok"] else {"failure": GATE})))
    logger.info("Shoe source %s/%s: insole %s (%s shoe, cover %.3f, vamp %.3f, shaft %s)", iid, ssig,
                "accepted" if gates["ok"] else "refused", res.get("kind") or "closed", gates["insole_cover"],
                res["vamp_cover"], shaft.get("class"))
    if not gates["ok"]:
        raise StepRefused(f"{gates.get('refusal') or 'insole refused'} ({'; '.join(gates['reasons'])})", gates)


#: The steps this module runs, in order.
_RUNNERS: Dict[str, Callable[[str, str, int, Path], None]] = {
    "source": _step_source, "empty": _step_empty, "cutout": _step_cutout, "mesh": _step_mesh,
    "insole": _step_insole,
}


# --- public -----------------------------------------------------------------------------------------------------------

def _lock(iid: str):
    from app.core.keyed_lock import keyed_lock
    return keyed_lock("footwear_source", iid)


def _regate_stored_mesh(iid: str, ssig: str, d: Path, record: Dict[str, Any]) -> bool:
    """A187: a mesh step refused by its gates whose stored delivery (``raw.glb``) now passes them — the limit is
    an instance setting and may have been lowered since — is prepared and accepted again from that file, without
    a mesher call. Only when the record's measured numbers already pass ``mesh_gates()`` (cheap test first); the
    decimation + gates then run for real (``_prepare_mesh``) and decide. ``True`` when the step is now accepted."""
    from app.core.footwear_gates import check_gates, mesh_gates
    gates = record.get("gates") or {}
    raw = d / "raw.glb"
    if (record.get("accepted") is not False or str(record.get("failure") or GATE) != GATE
            or not raw.is_file() or not (d / "cutout.png").is_file()):
        return False
    if not check_gates({k: gates.get(k) for k in ("component_share", "mesh_iou")}, mesh_gates())[0]:
        return False
    candidate = d / ".prepared.candidate.glb"
    try:
        entry = _prepare_mesh(raw, candidate, _cutout_alpha(d / "cutout.png"), 1,
                              {"backend": record.get("backend", ""), "routing": record.get("routing") or {}})
        logger.info("Shoe source %s/%s: stored mesh re-gated %s (component %.4f, iou %.4f)", iid, ssig,
                    "accepted" if entry["ok"] else "refused", entry["gates"]["component_share"],
                    entry["gates"]["mesh_iou"])
        if not entry["ok"]:
            return False
        _drop_from(d, "insole")
        _move(candidate, d / "prepared.glb")
        extra = {k: record[k] for k in ("collected_job", "fallback_from") if record.get(k)}
        _set_step(d, "mesh", _mesh_record(entry, list(record.get("attempts") or []) + [entry], True,
                                          prepared_sha256=_sha256(d / "prepared.glb"), regated=True, **extra))
        return True
    except Exception as e:  # noqa: BLE001 — the refusal stays as it was
        logger.warning("Shoe source %s/%s: re-gating the stored mesh failed: %s", iid, ssig, e)
        return False
    finally:
        candidate.unlink(missing_ok=True)


#: A176: ``run_source``'s error for a step kept refused (``keep_refused``) — the offer, no new job.
KEPT_REFUSED = ("{step} was refused by its gates — not run again on its own; Regenerate the {step} in the piece "
                "dialog (one hub job) or accept the refused result")


def run_source(item_id: str, *, steps: Optional[List[str]] = None, force: bool = False,
               on_step: Callable[[str], None] = lambda s: None,
               keep_refused: Tuple[str, ...] = ()) -> Dict[str, Any]:
    """Run the item's source steps (all of them, or ``steps``) under the item
    lock; a done step is skipped unless ``force``. ``on_step(step)`` is called
    before a step runs. -> ``{ok True, ssig, ran}`` or ``{ok False, ssig,
    step, error, gates, error_type, failure, ran}`` (``failure`` = ``GATE`` /
    ``BACKEND`` / ``LOAD``; a step whose input is missing fails the same way,
    naming the step to run first)."""
    iid = item_dir(item_id).name
    wanted = list(_RUNNERS) if steps is None else list(steps)
    unknown = [s for s in wanted if s not in _RUNNERS]
    if unknown:
        raise ValueError(f"unknown shoe source step(s): {unknown}")
    with _lock(iid):
        cur = current(iid)
        ssig, seed = cur["ssig"], cur["seed"]
        d = source_dir(iid, ssig)
        ran: List[str] = []
        for step in _RUNNERS:
            if step not in wanted or (not force and step_done(iid, ssig, step)):
                continue
            record = step_record(iid, ssig, step)
            if not force and step == "mesh" and _regate_stored_mesh(iid, ssig, d, record):
                ran.append(step)  # A187: the stored delivery passes the current limit — no new hub job
                continue
            if (not force and step in keep_refused and record.get("accepted") is False
                    and str(record.get("failure") or GATE) == GATE):
                # A176: read under the item lock — a run queued behind the one that was refused sees its record.
                logger.info("Shoe source %s/%s: %s refused by its gates — kept, not run again", iid, ssig, step)
                return {"ok": False, "ssig": ssig, "step": step, "error": KEPT_REFUSED.format(step=step),
                        "gates": record.get("gates") or {}, "error_type": "GateRefused", "failure": GATE,
                        "kept_refused": True, "ran": ran}
            on_step(step)
            d.mkdir(parents=True, exist_ok=True)
            _drop_from(d, step)
            try:
                _RUNNERS[step](iid, ssig, seed, d)
            except StepRefused as e:
                if e.failure == GATE and step in CARRY_STEPS and _carry_acceptance(iid, ssig, d, step, record):
                    ran.append(step)  # the user's acceptance carried over to the same refusal, no worse
                    continue
                logger.warning("Shoe source %s/%s: step %s failed: %s", iid, ssig, step, e)
                cause = e.__cause__ if e.__cause__ is not None else e
                return {"ok": False, "ssig": ssig, "step": step, "error": str(e) or type(e).__name__,
                        "gates": e.gates, "error_type": type(cause).__name__, "failure": e.failure, "ran": ran}
            except Exception as e:  # noqa: BLE001 — the caller gets the step, the error and the gates
                logger.warning("Shoe source %s/%s: step %s failed: %s", iid, ssig, step, e)
                cause = e.__cause__ if isinstance(e, StepRefused) and e.__cause__ is not None else e
                failure, error = (e.failure, str(e)) if isinstance(e, StepRefused) else failure_of(e)
                from app.blender import outcome as oc
                ended = oc.of_exception(e)  # a retryable run end rides along: the retry budget counts it
                return {"ok": False, "ssig": ssig, "step": step, "error": error or type(e).__name__,
                        "gates": getattr(e, "gates", {}), "error_type": type(cause).__name__, "failure": failure,
                        "ran": ran, **({"outcome": ended} if oc.is_retryable(ended) else {})}
            ran.append(step)
        return {"ok": True, "ssig": ssig, "ran": ran}


# --- "Accept anyway" (2026-11-25) ------------------------------------------------------------------------------------
#: The steps a gate can refuse and the user can accept anyway: the empty shoe, the mesh, the insole. ``source`` and
#: ``cutout`` have no gate (they only fail when a backend fails — nothing to accept).
ACCEPTABLE_STEPS: Tuple[str, ...] = ("empty", "mesh", "insole")
#: The steps whose acceptance a re-run takes over (``_carry_acceptance``): the insole is measured again on the SAME
#: mesh when the analysis version changes; a new mesh or a new empty shoe is a new delivery — its acceptance ends.
CARRY_STEPS: Tuple[str, ...] = ("insole",)
NOT_REFUSED = "The {step} step is not refused by its gates — there is nothing to accept"
NOT_ACCEPTED_BY_YOU = "The {step} step is not accepted by you — there is nothing to undo"
NOTHING_KEPT = "The refused {step} result is not kept on disk — regenerate the step"


def _limits_of(step: str) -> Dict[str, Tuple[str, Any]]:
    """``{gate: (kind, limit)}`` of a step's gate tables (``footwear_gates`` / ``footwear_insole``)."""
    from app.core import footwear_gates, footwear_insole
    if step == "empty":
        table = footwear_gates.EMPTY_GATES
    elif step == "mesh":
        table = footwear_gates.mesh_gates()
    else:
        table = {**footwear_insole.INSOLE_GATES, **footwear_insole.SHAFT_GATES, **footwear_insole.OPEN_GATES}
    return {key: (spec[0], spec[1]) for key, spec in table.items()}


def _refused_values(step: str, gates: Dict[str, Any]) -> Optional[Dict[str, Tuple[str, float]]]:
    """``fit_attempts.refused_values`` of a refused step's gates (its reasons name the gate first)."""
    from app.core.fit_attempts import refused_values
    gates = gates if isinstance(gates, dict) else {}
    metrics = {k: v for k, v in gates.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    return refused_values(gates.get("reasons"), {"limits": _limits_of(step), "metrics": metrics})


def _carry_acceptance(iid: str, ssig: str, d: Path, step: str, before: Dict[str, Any]) -> bool:
    """A re-run of ``step`` refused again: when the record before it was accepted by the user (``user_accepted``)
    and the new refusal names the same gates, none worse (``fit_attempts.carries``), the acceptance holds for the new
    result — recorded accepted with ``user_accepted.carried`` — and True. Else False (the refusal stands)."""
    from app.core.fit_attempts import carries
    block = before.get("user_accepted") if isinstance(before, dict) else None
    if not isinstance(block, dict):
        return False
    new = step_record(iid, ssig, step)
    if new.get("accepted") is not False or not carries(_refused_values(step, block.get("gates") or {}),
                                                       _refused_values(step, new.get("gates") or {})):
        return False
    _accept_record(iid, ssig, d, step, new, carried_from=str(block.get("at") or ""))
    logger.info("Shoe source %s/%s: the user's acceptance of the %s step carried over (same refusal, no worse)",
                iid, ssig, step)
    return True


def _accept_record(iid: str, ssig: str, d: Path, step: str, record: Dict[str, Any], *, carried_from: str = "") -> None:
    """Make the refused result of ``step`` the step's output and record it accepted by the user."""
    from app.core.timeutils import utc_now_iso
    gates = record.get("gates") or {}
    extra: Dict[str, Any] = {}
    if step == "empty":
        attempts = [a for a in record.get("attempts") or [] if isinstance(a, dict) and isinstance(a.get("attempt"), int)
                    and (d / f"empty.try{a['attempt']}.png").is_file()]
        if not attempts:
            raise FileNotFoundError(NOTHING_KEPT.format(step=step))
        last = attempts[-1]
        _copy(d / f"empty.try{last['attempt']}.png", d / "empty.png")
        gates = last.get("gates") or gates
        extra["attempt"] = last["attempt"]
    elif step == "mesh":
        raw = d / "raw.glb"
        if not raw.is_file() or not (d / "cutout.png").is_file():
            raise FileNotFoundError(NOTHING_KEPT.format(step=step))
        candidate = d / ".prepared.candidate.glb"
        try:
            entry = _prepare_mesh(raw, candidate, _cutout_alpha(d / "cutout.png"), 1,
                                  {"backend": record.get("backend", ""), "routing": record.get("routing") or {}})
            _move(candidate, d / "prepared.glb")
        finally:
            candidate.unlink(missing_ok=True)
        gates = entry.get("gates") or gates
        extra["prepared_sha256"] = _sha256(d / "prepared.glb")
    else:  # insole: the analysis is insole.json as written; a pending cap is cut now (file and analysis agree)
        if not (d / "insole.json").is_file():
            raise FileNotFoundError(NOTHING_KEPT.format(step=step))
        if record.get("cap_pending"):
            from app.core.garment_store import read_record
            res, removed, stripped, _p, _f = _strip_cap_of(d / "prepared.glb")
            if removed and stripped is not None:
                _write_bytes(d / "prepared.glb", stripped)
                old = read_record(d / "insole.json")
                res["image"] = old.get("image")
                _write_record(d / "insole.json", res)
                extra["cap_removed"] = removed
    reasons = list(gates.get("reasons") or []) if isinstance(gates, dict) else []
    block = {"at": utc_now_iso(), "ssig": ssig, "gates": gates, "reasons": reasons,
             "error": str(record.get("error") or "; ".join(reasons))}
    if carried_from:
        block["carried"] = {"from": carried_from}
    entry = {k: v for k, v in record.items() if k not in ("failure", "cap_pending", "error")}
    _set_step(d, step, {**entry, **extra, "accepted": True, "gates": gates, "user_accepted": block})


def accept_step(item_id: str, step: str) -> Dict[str, Any]:
    """"Accept anyway" (2026-11-25): the refused result of ``step`` (``ACCEPTABLE_STEPS``) of the item's CURRENT
    source becomes the step's output, accepted by the user — the record keeps its gates and reasons and gains
    ``user_accepted {at, ssig, gates, reasons, error}``. A record measured by an older analysis (``stale_record``)
    is measured again first, and a refused mesh whose stored delivery passes today's gates is re-gated (A187):
    passed, nothing is accepted (``remeasured`` True, ``user_accepted`` None); refused again, the acceptance takes
    the fresh record. The mesh: ``raw.glb`` decimated as the mesh step does (CPU);
    the empty shoe: its last kept attempt; the insole: ``insole.json`` as measured (a cap held back is cut now). The
    later steps are dropped — the chain runs them from it (the insole and the fit on the CPU, 0 hub jobs). One per
    item: every wearer's fit reads it. ValueError for an unknown step or one that is not refused by its gates;
    FileNotFoundError when the refused result is not kept. ``{item_id, ssig, step, remeasured, user_accepted}``."""
    if step not in ACCEPTABLE_STEPS:
        raise ValueError(f"step must be one of {', '.join(ACCEPTABLE_STEPS)}")
    iid = item_dir(item_id).name
    with _lock(iid):
        cur = current(iid)
        ssig = cur["ssig"]
        d = source_dir(iid, ssig)
        record = step_record(iid, ssig, step)
        if record.get("accepted") is not False or str(record.get("failure") or GATE) != GATE:
            raise ValueError(NOT_REFUSED.format(step=step))
        remeasured = False
        if stale_record(step, record) or (step == "mesh" and _regate_stored_mesh(iid, ssig, d, record)):
            # 2026-11-26: a refusal recorded by an older analysis is never what the user accepts — the step is
            # measured again under the current version first (CPU, 0 hub jobs; the mesh: A187's re-gate of the
            # stored delivery). Passed: nothing is left to accept. Refused again: the acceptance takes the fresh
            # record (a fit reads only an insole of the current version, ``garment_footwear.step_done``).
            remeasured = True
            if step_record(iid, ssig, step).get("accepted") is not True:
                _drop_from(d, step)
                try:
                    _RUNNERS[step](iid, ssig, cur["seed"], d)
                except StepRefused as e:
                    if e.failure != GATE:
                        raise ValueError(str(e)) from e
            record = step_record(iid, ssig, step)
            if step_done(iid, ssig, step):
                logger.info("Shoe source %s/%s: %s measured again under the current analysis — accepted by its "
                            "gates, nothing to accept", iid, ssig, step)
                return {"item_id": iid, "ssig": ssig, "step": step, "remeasured": True, "user_accepted": None}
        later = ITEM_STEPS[ITEM_STEPS.index(step) + 1:]
        if later:
            _drop_from(d, later[0])
        _accept_record(iid, ssig, d, step, record)
        logger.info("Shoe source %s/%s: %s accepted by the user (refused: %s)", iid, ssig, step,
                    record.get("error") or "; ".join((record.get("gates") or {}).get("reasons") or []))
        return {"item_id": iid, "ssig": ssig, "step": step, "remeasured": remeasured,
                "user_accepted": step_record(iid, ssig, step).get("user_accepted")}


def undo_accept_step(item_id: str, step: str) -> Dict[str, Any]:
    """Undo "Accept anyway" of ``step``: the step is refused again as it was (``failure`` gate, its reasons), its output
    goes (the empty shoe's ``empty.png``, the mesh's ``prepared.glb`` — ``raw.glb`` stays —, the insole's held-back cap
    restored from ``raw.glb``) and so do the later steps. The fits made from it become outdated (``fit_state``).
    ValueError when the step is not accepted by the user. ``{item_id, ssig, step}``."""
    if step not in ACCEPTABLE_STEPS:
        raise ValueError(f"step must be one of {', '.join(ACCEPTABLE_STEPS)}")
    iid = item_dir(item_id).name
    with _lock(iid):
        ssig = current_ssig(iid)
        d = source_dir(iid, ssig)
        record = step_record(iid, ssig, step)
        block = record.get("user_accepted")
        if record.get("accepted") is not True or not isinstance(block, dict):
            raise ValueError(NOT_ACCEPTED_BY_YOU.format(step=step))
        later = ITEM_STEPS[ITEM_STEPS.index(step) + 1:]
        if later:
            _drop_from(d, later[0])
        if step == "empty":
            with write_gate.writing():
                (d / "empty.png").unlink(missing_ok=True)
        elif step == "mesh":
            with write_gate.writing():
                (d / "prepared.glb").unlink(missing_ok=True)
        elif record.get("cap_removed") and (d / "prepared.glb").is_file():
            _restore_prepared(iid, ssig, d)
        entry = {k: v for k, v in record.items() if k not in ("user_accepted", "cap_removed", "prepared_sha256")}
        _set_step(d, step, {**entry, "accepted": False, "failure": GATE, "error": block.get("error") or ""})
        logger.info("Shoe source %s/%s: the user's acceptance of the %s step undone", iid, ssig, step)
        return {"item_id": iid, "ssig": ssig, "step": step}


def regenerate(item_id: str, step: str) -> str:
    """Start a new source from ``step`` on: ``current.json`` gets ``seed + 1``,
    the accepted outputs of the steps BEFORE ``step`` are copied from the old
    ssig folder (records marked ``copied_from``), the new ssig is returned.
    Copying stops at the first step that is not done."""
    if step not in ITEM_STEPS:
        raise ValueError(f"unknown shoe source step {step!r}")
    iid = item_dir(item_id).name
    with _lock(iid):
        cur = current(iid)
        old, seed = cur["ssig"], cur["seed"] + 1
        new = ssig_for(iid, seed)
        od, nd = source_dir(iid, old), source_dir(iid, new)
        nd.mkdir(parents=True, exist_ok=True)
        _drop_from(nd, ITEM_STEPS[0])
        for s in ITEM_STEPS[:ITEM_STEPS.index(step)]:
            if not step_done(iid, old, s):
                break
            for name in _STEP_FILES[s]:
                if (od / name).is_file():
                    _write_bytes(nd / name, (od / name).read_bytes())
            _set_step(nd, s, {**step_record(iid, old, s), "copied_from": old})
        _write_record(item_dir(iid) / _CURRENT, {"ssig": new, "seed": seed})
        logger.info("Shoe source %s: regenerate from %s, %s -> %s", iid, step, old, new)
        return new


#: ``collect_mesh_job``'s answer when the step itself fails (decimation) — the job was fine.
STEP_FAILED = "step_failed"


class SourceBusy(RuntimeError):
    """A step of the item's shoe source is running (its item lock is held): a collected job would race it."""


def collect_mesh_job(item_id: str, job_id: str) -> Dict[str, Any]:
    """Collect a FINISHED gateway ``mesh_footwear`` job by its id as the ``mesh`` step of the item's CURRENT
    source — the way back to a mesh step whose run outlived our own poll (timeout, server restart).

    Under the item lock, taken WITHOUT waiting: ``SourceBusy`` while any step of the source runs. Needs the
    accepted cut-out (``FileNotFoundError`` otherwise — the mesh_iou gate reads it).
    ``get_image_service().fetch_mesh_job`` (rig ``none``) downloads into a staging folder, where the SAME
    decimation + gates as a fresh attempt run (``_prepare_mesh``). Accepted: the mesh step and every later one
    are dropped (like a step run), then ``raw.glb`` + ``prepared.glb`` and the same record (one attempt) plus
    ``collected_job`` = the job's full id; the insole (CPU) runs on the next run.

    A refused or failed fetch NEVER touches an accepted mesh or the insole after it (a wrong pasted id must not
    destroy a good shoe): nothing is written, the answer carries ``kept: True``. Only without an accepted mesh
    is it recorded like the step's own refusal / failure.

    Returns ``{status: "accepted" | "refused", ssig, job_id, record?, reasons?, gates?, error?, kept?}``,
    ``{status: STEP_FAILED, ssig, job_id, error, failure, kept}`` when the decimation fails, else the fetch's
    own answer with nothing written (``queued`` / ``running`` + ``progress``, or ``unknown`` / ``forbidden`` /
    ``failed`` / ``rig_mismatch`` / ``error`` + ``error``). Blocking (download + Blender)."""
    import tempfile
    from app.imagegen.service import get_image_service
    iid = item_dir(item_id).name
    lock = _lock(iid)
    if not lock.acquire(blocking=False):
        raise SourceBusy("A step of this shoe source is running — fetch the job once it has ended")
    try:
        ssig = current(iid)["ssig"]
        d = source_dir(iid, ssig)
        cutout = d / "cutout.png"
        if not step_done(iid, ssig, "cutout"):
            raise FileNotFoundError("the shoe cut-out is missing — run the cutout step first")
        alpha = _cutout_alpha(cutout)
        staging = Path(tempfile.mkdtemp(prefix=".fetch-", dir=d))
        candidate = staging / "candidate.glb"
        try:
            res = get_image_service().fetch_mesh_job(job_id, str(staging / "raw.glb"), rig="none")
            if res.get("status") != "stored":
                return res
            full = str(res.get("job_id") or job_id)
            delivered = Path(str(res.get("path") or ""))
            if delivered.suffix.lower() != ".glb" or not delivered.is_file():
                return {"status": "error", "ssig": ssig, "job_id": full,
                        "error": f"job {full} delivered no GLB ({delivered.name or 'nothing'})"}
            kept = step_done(iid, ssig, "mesh")
            try:
                entry = _prepare_mesh(delivered, candidate, alpha, 1,
                                      {"backend": res.get("backend", ""), "routing": {}})
            except Exception as e:  # noqa: BLE001 — the step failed, the job was fine
                failure, error = failure_of(e)
                attempts = [{"attempt": 1, "ok": False, "failure": failure, "error": error}]
                logger.warning("Shoe source %s/%s: collected job %s failed: %s", iid, ssig, full, error)
                if not kept:
                    _drop_from(d, "mesh")
                    _set_step(d, "mesh", _mesh_record({}, attempts, False, failure=failure, error=error,
                                                      collected_job=full))
                return {"status": STEP_FAILED, "ssig": ssig, "job_id": full, "error": error, "failure": failure,
                        "gates": {"attempts": attempts}, "kept": kept}
            entry["collected_job"] = full
            logger.info("Shoe source %s/%s: collected job %s %s (component %.4f, iou %.4f)", iid, ssig, full,
                        "accepted" if entry["ok"] else ("refused, accepted mesh kept" if kept else "refused"),
                        entry["gates"]["component_share"], entry["gates"]["mesh_iou"])
            if entry["ok"]:
                _drop_from(d, "mesh")
                _move(delivered, d / "raw.glb")
                _move(candidate, d / "prepared.glb")
                record = _mesh_record(entry, [entry], True, collected_job=full,
                                      prepared_sha256=_sha256(d / "prepared.glb"))
                _set_step(d, "mesh", record)
                return {"status": "accepted", "ssig": ssig, "job_id": full, "record": record}
            refused = {"status": "refused", "ssig": ssig, "job_id": full, "gates": entry["gates"],
                       "reasons": list(entry["gates"]["reasons"]), "kept": kept,
                       "error": f"shoe mesh refused ({', '.join(entry['gates']['reasons'])})"}
            if kept:
                return refused  # the accepted mesh and its insole stay exactly as they are
            _drop_from(d, "mesh")
            _move(delivered, d / "raw.glb")
            record = _mesh_record(entry, [entry], False, failure=GATE, collected_job=full)
            _set_step(d, "mesh", record)
            return {**refused, "record": record}
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    finally:
        lock.release()


# --- GC -------------------------------------------------------------------------------------------------------------

def collect(*, dry_run: bool = False, explicit: bool = False) -> Dict[str, Any]:
    """GC of the world shoe sources ``<world>/footwear/`` (plan 2026-11-10-footwear-rigid-shoes Task 26). Roots:
    every EXISTING footwear item (``garment_set.garment_kind_of``) keeps its current ssig folder — a feet piece that
    left own mesh for another mode too, unless ``explicit`` (a cleanup a person asked for) —, and every ssig a
    kept footwear fit record names (``record.ssig`` of an accepted fit — on the base or an outfit body — of any
    character, dormant and pooled ones included) stays too; everything else under the root goes: the ssig folders
    nobody names, the whole folder of an item that no longer exists or is no footwear, and the dot entries of
    aborted writes (``.<name>.tmp``, ``.staging``) older than ``artefact_graph.TEMP_GRACE_S``. An item whose source
    chain runs (its ``footwear_source`` lock held) is left for the next sweep, and one a variant carries unchanged
    is its base's. ``{dry_run, roots, removed: [paths], deleted_files, freed_bytes, skipped: [item ids]}``; with
    ``dry_run`` nothing is deleted. Never raises on a single entry."""
    import shutil
    import time
    from app.core import garment_set, garment_store
    from app.core.artefact_graph import TEMP_GRACE_S
    from app.models.character import list_available_characters
    from app.models.inventory import get_item, list_items
    report: Dict[str, Any] = {"dry_run": dry_run, "roots": 0, "removed": [], "deleted_files": 0, "freed_bytes": 0,
                              "skipped": []}
    base = root()
    if not base.is_dir():
        return report
    carried = variant_base.carried_objects()
    keep: Dict[str, set] = {}
    for item in list_items():
        iid = str(item.get("id") or "")
        if iid and (garment_set.garment_kind_of(item) == garment_set.FOOTWEAR
                    or (not explicit and garment_set.left_footwear(item))):
            try:
                keep.setdefault(iid, set()).add(current_ssig(iid))
            except ValueError:
                continue
    for name in list_available_characters(include_pooled=True, include_dormant=True):
        try:
            groups = garment_store.stored_groups(name)
        except Exception:  # noqa: BLE001 — one character never blocks the sweep
            logger.exception("Footwear source GC: garments of %s unreadable", name)
            continue
        for (iid, _fsig), files in groups.items():
            for path in files:
                # the fit records: ``garments/<item>_<fsig>.json`` and ``bodies/<body>/<item>_<fsig>.json``
                in_root = path.parent == garment_store._root(name)
                if path.suffix != ".json" or garment_store.is_strands_sidecar(path) \
                        or not (in_root or garment_store.body_of(path)):
                    continue
                record = garment_store.read_record(path)
                if record.get("accepted") is True and record.get("kind") == garment_set.FOOTWEAR and record.get("ssig"):
                    keep.setdefault(iid, set()).add(str(record["ssig"]))
    report["roots"] = sum(len(v) for v in keep.values())
    now = time.time()

    def remove(path: Path) -> None:
        report["removed"].append(str(path))
        if dry_run:
            return
        files = [p for p in path.rglob("*") if p.is_file()] if path.is_dir() else [path]
        size = sum(p.stat().st_size for p in files if p.exists())
        with write_gate.writing():
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        report["deleted_files"] += len(files)
        report["freed_bytes"] += size

    for folder in sorted(base.iterdir()):
        if not folder.is_dir() or folder.is_symlink():
            continue
        iid = folder.name
        if ("item", iid) in carried:
            continue        # the characters of the base wear what lies here: its own sweep decides
        if iid not in keep or get_item(iid) is None:
            try:
                remove(folder)
            except OSError as e:
                logger.warning("Footwear source GC: %s not removed: %s", folder, e)
            continue
        lock = _lock(iid)
        if not lock.acquire(blocking=False):
            report["skipped"].append(iid)
            continue
        try:
            for entry in sorted(folder.iterdir()):
                name = entry.name
                if name.startswith("."):
                    try:
                        newest = max([entry.stat().st_mtime] + [p.stat().st_mtime for p in entry.rglob("*")]) \
                            if entry.is_dir() else entry.stat().st_mtime
                    except OSError:
                        continue
                    if now - newest >= TEMP_GRACE_S:
                        remove(entry)
                    continue
                if entry.is_dir() and _SSIG_RE.match(name) and name not in keep[iid]:
                    remove(entry)
        except OSError as e:
            logger.warning("Footwear source GC: %s not walked: %s", folder, e)
        finally:
            lock.release()
    if report["removed"] and not dry_run:
        logger.info("Footwear source GC: %d entr%s removed (%d file(s), %.1f MB)", len(report["removed"]),
                    "y" if len(report["removed"]) == 1 else "ies", report["deleted_files"],
                    report["freed_bytes"] / 1e6)
    return report
