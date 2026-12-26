"""What the prop, location and room model routes share: reading the fields of a request, starting a run, answering.

Used by app/routes/world.py and app/routes/prop_variants.py. The functions refuse with HTTPException, as they did when
they lived in the route."""
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, UploadFile

from app.core.explicit_backend import require_explicit_backend_async
from app.core.upload_limits import ensure_image, read_upload_capped


def mesh_int(val) -> int:
    """Optional per-run mesh override from a JSON body (0/invalid = unset)."""
    try:
        return max(0, int(float(val)))
    except (TypeError, ValueError):
        return 0


def mesh_lod(data: Dict[str, Any], key: str = "lod_faces") -> Any:
    """The requested LOD stage of a mesh run, THREE-VALUED (ruling V9).

    ``None`` — the body said nothing, and the store may fall back to whatever
    the subject states for its distance mesh (a prop variant's
    ``target_faces_low``). An EMPTY LIST — the caller switched the stage OFF
    explicitly, and nothing is derived. A number — that stage is asked for.

    Without the distinction a dialog's "also bake a low stage" checkbox would
    stop controlling anything the moment its subject carried a budget:
    unchecking it sends no value, and "no value" used to mean "decide for me".

    A SCALAR that is not a usable face count — ``0``, a negative number, a
    string, ``[]``, ``[0]`` — is read as the explicit OFF, i.e. ``[]``, not as
    "say nothing". Only a missing key (or ``null``) is silence: a caller that
    puts the field in the body has spoken, and "0 faces" is the same statement
    as an unchecked box. That is why a garbled value never falls back to the
    subject's stored ``target_faces_low``.
    """
    if key not in data or data.get(key) is None:
        return None
    raw = data.get(key)
    if isinstance(raw, (list, tuple)):
        return [n for n in (mesh_int(v) for v in raw) if n]
    return mesh_int(raw) or []


def tier_name(val) -> str:
    """Requested resolution tier from a body/form field ('' = the default
    tier). Unknown names are not rejected — the store answers with what it
    has (plan-3d-lod-und-betreten.md)."""
    from app.core.model_store import DEFAULT_TIER, normalize_tier
    return normalize_tier(val) or DEFAULT_TIER


def view_args(data: Dict[str, Any]) -> Tuple[str, bool, Optional[int], List[str]]:
    """The VIEW fields of a prop generate body: ``(view, front_reference,
    reference_variant, views)``. Shared by both generate routes so the two can
    never disagree about what a view request means.

    ``view`` names which of the four views an IMAGE run renders and
    ``front_reference`` whether a front image is slotted as its appearance
    reference; ``reference_variant`` says WHOSE front that is — absent means
    the rendering variant's own (an extra view keeping the appearance of the
    picture beside it), an index means another variant's, which is how a new
    version of the object is authored from the one before it. ``views`` names
    the extra views a MESH run sends along to the mesh alias. An extra view
    belongs to an ``image_only`` run only — a full run meshes from the FRONT
    image, so rendering a back view in the same breath would mesh a picture
    nobody made.

    An index this prop has no variant for is NOT rejected here: a missing
    reference image has always meant "render from text alone, and say so in
    the log", and a stale index is the same kind of miss."""
    from app.core.view_prompts import EXTRA_VIEWS, is_view
    view = str(data.get("view") or "front").strip()
    if not is_view(view):
        raise HTTPException(status_code=400,
                            detail="view must be front, back, left or right")
    if view != "front" and not bool(data.get("image_only")):
        raise HTTPException(status_code=400, detail="view requires image_only")
    raw_views = data.get("views") or []
    if not isinstance(raw_views, list) or any(v not in EXTRA_VIEWS
                                              for v in raw_views):
        raise HTTPException(status_code=400,
                            detail="views must be a list of back/left/right")
    raw_ref = data.get("reference_variant")
    ref_variant: Optional[int] = None
    if raw_ref is not None and raw_ref != "":
        try:
            ref_variant = int(raw_ref)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400,
                                detail="reference_variant must be an index")
    return (view, bool(data.get("front_reference")), ref_variant,
            list(raw_views))


def shrink_body(data: Any) -> Dict[str, Any]:
    """Parsed body of a low-variant request (body: {file, backend?, face_num?,
    texture_size?}). ``file`` is a STORED gallery file of the subject — the
    reduction reads a mesh, not an image."""
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    source_file = str(data.get("file") or "").strip()
    if not source_file:
        raise HTTPException(status_code=400,
                            detail="file required (a stored model of this subject)")
    return {"source_file": source_file,
            "backend_glob": str(data.get("backend") or "").strip(),
            "face_num": mesh_int(data.get("face_num")) or None,
            "texture_size": mesh_int(data.get("texture_size")) or None}


def shrink_start(trigger, *args: Any, **kwargs: Any) -> Dict[str, Any]:
    """Run a ``trigger_shrink`` and map its outcome to the HTTP answer.

    A source mesh the reduction cannot use (no UVs / no texture) is a bad
    REQUEST, not a failure to report later: the gateway job would die with a
    permanent input error, so the reason goes back as a 400 instead."""
    from app.core.model_validate import MeshNotShrinkable
    try:
        started = trigger(*args, **kwargs)
    except MeshNotShrinkable as e:
        raise HTTPException(status_code=400, detail=e.reason) from e
    return {"status": "generating" if started else "already_running"}


def lod_result(build, *args: Any, ratio: float = 0.0,
                kind: str = "prop") -> Dict[str, Any]:
    """Run a store's ``build_low_tier`` for the admin's explicit rebuild and
    map its outcome to the HTTP answer.

    Blocking on purpose (the character twin does the same): a CPU reduction
    takes seconds, not the minutes a GPU mesh job takes, so the panel gets the
    triangle counts back instead of polling for them. ``force`` is always set —
    the button IS the decision, so it also overrides the "build distance meshes
    on demand" switch and an existing low tier (whose file stays in the
    gallery; the new one is a fresh entry, not an overwrite)."""
    from app.blender import refine, runner
    ratio = float(ratio or refine.lod_ratio(kind))
    if not 0.02 <= ratio < 1:
        # A nonsensical request stays a 400 even on a host without Blender —
        # the request is wrong either way, and saying so is more useful than
        # blaming the environment.
        raise HTTPException(status_code=400,
                            detail="ratio must be between 0.02 and 1")
    # The same gate the panel shows the button behind: usable = switched on,
    # binary found AND it answers with a version.
    if not runner.status()["usable"]:
        raise HTTPException(status_code=503,
                            detail=refine.unavailable_reason()
                            or "blender is not usable")
    res = build(*args, ratio=ratio, force=True)
    if not res.get("ok"):
        err = res.get("error", "")
        raise HTTPException(status_code=404 if err == "no_model" else 503,
                            detail=err or "distance mesh build failed")
    return res


async def require_prop_picks(data: Dict[str, Any]) -> None:
    """Answer a dead explicit pick of a prop chain request with 503 before
    the background chain starts: the image pick unless the run only meshes,
    the mesh pick unless it only renders the image."""
    image_pick = str(data.get("image_backend") or "").strip()
    mesh_pick = str(data.get("mesh_backend") or "").strip()
    if image_pick and not data.get("mesh_only"):
        await require_explicit_backend_async(image_pick)
    if mesh_pick and not data.get("image_only"):
        await require_explicit_backend_async(mesh_pick, media="mesh")


def start_prop_generation(prop_id: str, data: Dict[str, Any], **kwargs: Any) -> bool:
    """Revalidate the paid target inside the allocator's author transaction."""
    from app.core.props import (trigger_generation, trigger_generation_repair,
                                PropRevisionConflict, PropGenerationUnavailable)
    try:
        if data.get("resume_op_id"):
            return trigger_generation_repair(
                prop_id, str(data["resume_op_id"]), variant=kwargs.get("variant"),
                variant_uid=str(data.get("variant_uid") or ""),
                base_revision=str(data.get("base_revision") or ""))
        return trigger_generation(
            prop_id, **kwargs,
            variant_uid=str(data.get("variant_uid") or ""),
            reference_variant_uid=str(data.get("reference_variant_uid") or ""),
            base_revision=str(data.get("base_revision") or ""),
            generation_target=data.get("generation_target"))
    except (PropRevisionConflict, PropGenerationUnavailable) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def prop_source_upload(prop_id: str, file: UploadFile,
                              variant: Any = None,
                              view: str = "front") -> Dict[str, Any]:
    """Store an uploaded image as ONE view of a variant's source image — the
    body of the source-upload route in ``routes/prop_variants.py``, which
    names the variant the admin has open.

    ``view`` picks one of the four views (front by default); the extra views
    are the further input images a multi-view mesher takes.

    The caller has already validated the prop (and the variant index), so a
    refusal here can only mean unreadable bytes."""
    from app.core.props import get_prop, save_source_image
    from app.core.view_prompts import is_view
    if not is_view(view):
        raise HTTPException(status_code=400, detail="view must be front, back, left or right")
    if not get_prop(prop_id):
        raise HTTPException(status_code=404, detail="Prop not found")
    contents = await read_upload_capped(file, what="Product shot")
    ensure_image(contents, filename=(file.filename or ""), what="Product shot")
    if not save_source_image(prop_id, contents, variant, view=view):
        raise HTTPException(status_code=400, detail="Not a readable image")
    return {"status": "ok"}
