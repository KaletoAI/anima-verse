"""Thumbnail serving for tile views (UI-8).

ONE route per image kind a tile view shows, mirroring the full-size route's
URL under the ``/thumbs`` prefix:

    /characters/{name}/images/{file}        -> /thumbs/characters/{name}/images/{file}?w=192
    /world/locations/{id}/gallery/{file}    -> /thumbs/world/locations/{id}/gallery/{file}?w=192
    /inventory/items/{id}/image             -> /thumbs/inventory/items/{id}/image?w=96
    /assets/props/{id}/source               -> /thumbs/assets/props/{id}/source?w=96
    /assets/surface-textures/{file}         -> /thumbs/assets/surface-textures/{file}?w=96

The client builds these by prepending ``/thumbs`` and appending ``?w=`` —
``thumbUrl()`` in ``packages/player-ui/src/thumbs.ts`` is the one place that
does it. The lightbox/full view keeps the original URL.

RESOLUTION AND SAFETY. Each route resolves its source through the SAME helper
and the SAME file-name check as the full-size route it mirrors
(``routes/characters.get_character_image``, ``routes/world.get_gallery_image``,
``routes/inventory.get_item_image_route``, ``routes/assets.get_prop_source``,
``routes/assets.get_surface_texture``), so a traversal-shaped name is a
400 here exactly as it is there, and no path can be reached through a
thumbnail that could not be reached full size.

AUTH. ``/thumbs/...`` is NOT on the public allowlist, so a session is
required — same as the full-size routes. The per-character policy in
``auth_dependency`` classifies ``/characters/{n}/images/{f}`` as PUBLIC
(``images`` is in ``_PUBLIC_CHARACTER_SEGMENTS``: any logged-in player may see
any character's pictures), and ``/thumbs/...`` is not a character-scoped path
at all, so it is likewise non-sensitive — the two classify the same way and
the prefix needs no entry in ``auth_dependency``.

CPU. The routes are sync ``def``, so FastAPI runs them in the threadpool: a
first request decodes a multi-megapixel PNG, which must never sit on the event
loop. Everything after the first request is an ETag revalidation on a file of
a few dozen kB.
"""
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from app.core.http_files import etag_file_response
from app.core.paths import get_storage_dir
from app.core.portrait_images import (
    PortraitProcessingError, character_image_path, transparent_portrait_path)
from app.core.thumbnails import THUMB_MEDIA_TYPE, get_thumbnail, parse_width

router = APIRouter(prefix="/thumbs", tags=["thumbs"])


def _check_filename(name: str) -> str:
    """The file-name check of the full-size routes, verbatim: a name that
    carries a separator or a parent reference is a 400."""
    if ".." in name or "/" in name or "\\" in name:
        raise HTTPException(status_code=400, detail="Invalid filename")
    return name


def _inside(directory: Path, path: Path) -> Path:
    """Belt and braces on top of :func:`_check_filename`: the resolved file
    must really lie under ``directory``. A symlink or an exotic name that got
    past the textual check cannot leave the gallery this way."""
    try:
        resolved = path.resolve()
        base = directory.resolve()
    except OSError:
        raise HTTPException(status_code=400, detail="Invalid filename")
    if resolved != base and base not in resolved.parents:
        raise HTTPException(status_code=400, detail="Invalid filename")
    return resolved


def _serve(src: Path, raw_width, request: Request):
    """Width check first (it is free), then the thumbnail, then ETag/304."""
    width = parse_width(raw_width)
    thumb = get_thumbnail(src, width)
    return etag_file_response(thumb, request, THUMB_MEDIA_TYPE)


@router.get("/characters/{character_name}/images/profile")
def thumb_character_profile_image(character_name: str, request: Request,
                                  w: str = "", transparent: bool = False):
    """Thumbnail of the character's profile picture.

    Declared BEFORE the generic image route so ``/images/profile`` keeps
    meaning "the profile picture" and is not looked up as a file of that name
    — exactly the order ``routes/characters.py`` uses for the full-size pair.
    Every small portrait in the UI (roster rows, phone avatars, post headers)
    points at this URL.
    """
    from app.models.character import get_character_profile_image

    width = parse_width(w)
    try:
        profile = get_character_profile_image(character_name) or ""
        if not profile:
            raise HTTPException(status_code=404, detail="No profile image")
        src = (transparent_portrait_path(character_name, profile)
               if transparent else character_image_path(character_name, profile))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Image not found")
    except PortraitProcessingError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _serve(src, width, request)


@router.get("/characters/{character_name}/images/{image_filename}")
def thumb_character_image(character_name: str, image_filename: str,
                          request: Request, w: str = "", transparent: bool = False):
    """Thumbnail of an original gallery image or a display-only alpha portrait."""
    width = parse_width(w)
    try:
        src = (transparent_portrait_path(character_name, image_filename)
               if transparent else character_image_path(character_name, image_filename))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Image not found")
    except PortraitProcessingError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _serve(src, width, request)


@router.get("/world/locations/{location_name}/gallery/{image_name}")
def thumb_location_gallery_image(location_name: str, image_name: str,
                                 request: Request, w: str = ""):
    """Thumbnail of a location gallery image (the admin gallery cards)."""
    from app.models.world import get_gallery_dir
    _check_filename(image_name)
    gallery_dir = get_gallery_dir(location_name)
    src = _inside(gallery_dir, gallery_dir / image_name)
    return _serve(src, w, request)


@router.get("/inventory/items/{item_id}/image")
def thumb_item_image(item_id: str, request: Request, w: str = ""):
    """Thumbnail of an item picture (inventory/gift/wardrobe icons).

    The file name comes from the item row, not from the URL — the same
    indirection the full-size route uses, so there is nothing to sanitise
    beyond the item id itself.
    """
    from app.models.inventory import get_item
    _check_filename(item_id)
    item = get_item(item_id)
    if not item or not item.get("image"):
        raise HTTPException(status_code=404, detail="No image")
    if item.get("_shared"):
        from app.core.paths import get_shared_dir
        item_dir = get_shared_dir() / "items" / item_id
    else:
        item_dir = get_storage_dir() / "items" / item_id
    src = _inside(item_dir, item_dir / item["image"])
    return _serve(src, w, request)


@router.get("/assets/props/{prop_id}/source")
def thumb_prop_source(prop_id: str, request: Request, w: str = "", variant: str = "", view: str = "front"):
    """Thumbnail of a prop's source picture (library rows). ``variant`` and ``view`` as on the full-size route:
    absent = the primary variant's front, an unknown one is a 404."""
    from app.core.props import source_path
    from app.core.view_prompts import is_view
    from app.routes.assets import _BAD_VARIANT, _variant_index
    idx = _variant_index(variant)
    src = source_path(prop_id, idx, view=view) if idx is not _BAD_VARIANT and is_view(view) else None
    if not src:
        raise HTTPException(status_code=404, detail="No image")
    return _serve(src.resolve(), w, request)


@router.get("/assets/surface-textures/{filename}")
def thumb_surface_texture(filename: str, request: Request, w: str = ""):
    """Thumbnail of one stored version of a surface texture."""
    from app.core.surface_textures import file_by_name
    _check_filename(filename)
    src = file_by_name(filename)
    if not src:
        raise HTTPException(status_code=404, detail="No image")
    return _serve(src.resolve(), w, request)
