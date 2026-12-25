"""World routes - manage locations and activities (user level)."""
import asyncio
import io
import os
from fastapi import (APIRouter, Request, HTTPException, Query, UploadFile,
                     File, Form, Depends)
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse, Response
from app.core.http_files import etag_matches
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from app.core.i18n import language_of
from app.core.log import get_logger
from app.core.play_origin import without_marks
from app.core.auth_dependency import require_admin, get_current_user
from app.core.explicit_backend import (require_explicit_backend,
                                       require_explicit_backend_async)
from app.core.upload_limits import (MODEL_UPLOAD_MAX_BYTES, ensure_image,
                                    guard_content_length, max_pack_bytes,
                                    read_upload_capped)

logger = get_logger("world")

from app.models.world import (
    list_locations, add_location, delete_location,
    rename_location, resolve_location, get_location_by_id,
    get_entry_room_id,
    update_location_position,
    get_background_path, get_background_file_path,
    get_background_images, toggle_background_image, remove_background_image,
    get_gallery_dir, list_gallery_images,
    save_gallery_prompt, get_all_gallery_prompts,
    set_gallery_image_room, get_gallery_image_rooms, remove_gallery_image_room,
    set_gallery_image_type, get_gallery_image_types, remove_gallery_image_type,
    set_gallery_image_meta, get_gallery_image_metas,
    get_room_by_id,
    clear_room_prompt_changed, clear_location_prompt_changed)
from app.core import world_ops
from app.core.task_queue import BEING_MADE
from app.imagegen.base import MediaGenerationDisabled

router = APIRouter(prefix="/world", tags=["world"])


# Avatar movement lives at POST /play/travel (app/routes/play.py): the world
# is a metre plane since E1, so the avatar walks a timed journey to a NAMED
# place instead of stepping from grid cell to grid cell. The two compass
# routes that used to sit here are gone without replacement.


# === Locations ===

@router.get("/locations")
def get_locations_route(request: Request,
                        character_name: str = Query("", alias="agent_name"),
                        view: str = Query(""), user=Depends(get_current_user)) -> Any:
    """List locations, optionally filtered by a character's inventory/state.

    Invisible locations are omitted; inaccessible ones get accessible=false.
    Without agent_name the full view is unfiltered. The conditional 3D view
    contains only world data and does not accept agent_name.
    """
    if view == "3d":
        if character_name:
            raise HTTPException(400, "view=3d is the world view; agent_name is not allowed")
        etag = f'"{world_ops.locations_rev()}"'
        headers = {"ETag": etag, "Cache-Control": "no-cache"}
        if etag_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=headers)
        return JSONResponse(world_ops.build_locations_payload_3d(), headers=headers)
    return world_ops.build_locations_payload(character_name, is_admin=user.get("role") == "admin")


@router.post("/locations")
async def create_location_route(request: Request) -> Dict[str, Any]:
    """Creates or updates a location.

    With ``create_new`` (the New and Copy dialogs) it only ever creates: a name
    that is taken, in any case, is a 409 with a message for the dialog.
    """
    data = await request.json()
    return await asyncio.to_thread(_create_location_route_sync, data, language_of(request.headers))


def _create_location_route_sync(data: Any, lang: str) -> Dict[str, Any]:
    """The blocking body of ``create_location_route`` — runs in the
    threadpool."""
    try:
        if data.get("create_new"):
            return world_ops.create_place(data, lang)
        return world_ops.create_location_with_extras(data)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/locations/seed-boundaries")
def seed_boundaries_route() -> Dict[str, Any]:
    """Draw the missing location boundaries — one explicit repair gesture.

    Every PLACED location without a drawn ``map3d.boundary`` but with a
    legacy ``plan_width_m`` gets that centred square written as its real,
    editable outline (contract v6; the transition synthesis that used to hand
    such a location a square on the fly ended 2026-08-19, so without this it
    has no area at all). Locations that already carry an outline are never
    touched, and one without a width has nothing to seed FROM — it is
    reported in ``skipped`` instead.

    Answers ``{"seeded": [id, …], "skipped": [id, …]}``.
    """
    try:
        return world_ops.seed_missing_boundaries()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/locations/{location_id}")
async def update_location_route(location_id: str, request: Request) -> Dict[str, Any]:
    """The save of the place, room and boundary editors (rename by ID).

    ``base_revision`` is the ``revision`` of the place in ``GET /world/locations``: 428 without it, 409 ``stale`` when
    the place changed since. The answer carries the next ``revision``. The items of the rooms are never written here.
    """
    data = await request.json()
    return await asyncio.to_thread(_update_location_route_sync,
                                   location_id, data, language_of(request.headers))


def _update_location_route_sync(location_id: str, data: Any, lang: str) -> Dict[str, Any]:
    """The blocking body of ``update_location_route`` — runs in the
    threadpool."""
    try:
        return world_ops.save_place(location_id, data, lang)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# --- World-Level Settings (Schritt 7, May 2026) ---------------------------
# Temperature/weather settings live in world_kv. Own endpoint so the setup tab
# can render a compact form without going through the generic admin-config
# machinery.

@router.get("/freeze-status")
def get_freeze_status() -> Dict[str, Any]:
    """Aktueller World-Freeze-Status (autonome Simulation eingefroren?)."""
    from app.models.world import is_world_frozen
    return {"frozen": is_world_frozen()}


@router.post("/freeze")
def freeze_world(
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Freezes the world: AgentLoop, hourly ticks and scheduler jobs
    pause. TaskQueue (image generation) + LLM tools stay
    active. Persistent (survives a restart). During an open World Dev
    free-mode run the wish is recorded on the run, so its end keeps the
    world frozen."""
    world_ops.freeze_world()
    logger.info("World freeze ACTIVATED (autonomous simulation paused)")
    return {"frozen": True}


@router.post("/unfreeze")
def unfreeze_world(
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Unfreezes the world — the autonomous simulation continues. Refused
    with 409 ``{detail, run_id}`` while a World Dev free-mode run is open."""
    from app.core.world_dev_runs import RunOpenError
    try:
        world_ops.unfreeze_world()
    except RunOpenError as e:
        return JSONResponse(status_code=409,
                            content={"detail": str(e), "run_id": e.run_id})
    logger.info("World freeze DEACTIVATED (autonomous simulation running)")
    return {"frozen": False}


@router.get("/game-time")
def get_game_time(lang: str = Query("en")) -> Dict[str, Any]:
    """Game clock info: system now, the world instant fully rendered, anchors,
    factor, freeze and the world CALENDAR.

    The clients tick locally from `game.total_seconds` + `factor` and derive
    their display with the `calendar` block — they never parse a date."""
    from app.core.timeutils import get_game_clock_info
    return get_game_clock_info(lang or "en")


def _game_time_from_body(raw: Any) -> Any:
    """Read the `game_time` field of the POST body into a ``GameTime``.

    Two accepted shapes — a canonical world stamp ``"Y0002-D109T14:00:00"``
    or the structured form ``{year, season, day, hour, minute}`` the header
    popover sends. Real dates/ISO strings are NOT accepted any more: the game
    clock runs on the world calendar (plan-game-calendar §2.7). Every problem
    raises ``ValueError`` with a message the caller turns into a 400.
    """
    from app.core.game_time import GameTime
    if isinstance(raw, str):
        return GameTime.parse(raw.strip())
    if not isinstance(raw, dict):
        raise ValueError("game_time must be a canonical stamp or an object")

    def _int(key: str, required: bool = True, default: int = 0) -> int:
        value = raw.get(key)
        if value is None or value == "":
            if required:
                raise ValueError(f"game_time.{key} is required")
            return default
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ValueError(f"game_time.{key} must be a number")

    season = str(raw.get("season") or "").strip()
    if not season:
        raise ValueError("game_time.season is required")
    year = _int("year")
    if year < 1:
        raise ValueError("game_time.year is 1-based")
    return GameTime.from_season(
        year, season, _int("day"),
        _int("hour", required=False), _int("minute", required=False),
        _int("second", required=False))


@router.post("/game-time")
async def post_game_time(
    request: Request,
    lang: str = Query("en"),
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Sets game time and/or tick factor.

    Body: ``{game_time?: {year, season, day, hour, minute} | "Y0002-D109T14:00:00",
    factor?: number}``."""
    data = await request.json()
    return await asyncio.to_thread(_post_game_time_sync, lang, _, data)


def _post_game_time_sync(lang: str, _: Dict[str, Any],
                         data: Any) -> Dict[str, Any]:
    """The blocking body of ``post_game_time`` — runs in the threadpool."""
    from app.core.timeutils import (get_game_clock_info, set_game_factor,
                                    set_game_time)
    raw_time = data.get("game_time")
    if isinstance(raw_time, str) and not raw_time.strip():
        raw_time = None
    raw_factor = data.get("factor")
    if raw_time is None and raw_factor is None:
        raise HTTPException(status_code=400, detail="game_time or factor required")
    # Factor first: set_game_factor re-anchors at the CURRENT game time; an
    # explicit game_time afterwards wins as the new anchor.
    if raw_factor is not None:
        try:
            factor = float(raw_factor)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="factor must be a number")
        if factor < 0:
            raise HTTPException(status_code=400, detail="factor must be >= 0")
        set_game_factor(factor)
    if raw_time is not None:
        try:
            set_game_time(_game_time_from_body(raw_time))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    info = get_game_clock_info(lang or "en")
    logger.info("Game time set: game=%s factor=%s",
                info["game"]["canonical"], info["factor"])
    return info


@router.get("/sleep-status")
def get_sleep_status() -> Dict[str, Any]:
    """Current world sleep status (are all NPCs asleep?)."""
    from app.models.world import is_world_sleeping
    return {"sleeping": is_world_sleeping()}


@router.post("/sleep")
def sleep_world_route(
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Sleep mode ON: all NPCs fall asleep at once — no more NPC LLM chat
    calls. Ticks, memory consolidation, scheduler, TaskQueue and the game
    clock keep running (unlike freeze)."""
    return world_ops.sleep_world()


@router.post("/wake")
def wake_world_route(
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Sleep mode OFF: NPCs put to sleep by sleep mode wake up; naturally
    sleeping ones keep sleeping."""
    return world_ops.wake_world()


@router.get("/settings")
def get_world_settings() -> Dict[str, Any]:
    """World-level settings (news channel presentation)."""
    return world_ops.build_world_settings_payload()


@router.put("/settings")
async def put_world_settings(request: Request) -> Dict[str, Any]:
    """Set world-level settings from the request body."""
    data = await request.json()
    return await asyncio.to_thread(_put_world_settings_sync, data)


def _put_world_settings_sync(data: Any) -> Dict[str, Any]:
    """The blocking body of ``put_world_settings`` — runs in the threadpool."""
    return world_ops.apply_world_settings(data)


@router.patch("/locations/{location_id}/position")
async def update_location_position_route(location_id: str, request: Request) -> Dict[str, Any]:
    """Place a location on the world map (metres) or unplace it.

    Body: ``{"pos_x": float|null, "pos_z": float|null, "yaw_deg": float?}``.
    A null or missing coordinate unplaces the location; a missing ``yaw_deg``
    leaves the stored rotation untouched.
    """
    data = await request.json()
    return await asyncio.to_thread(_update_location_position_route_sync,
                                   location_id, data)


def _update_location_position_route_sync(location_id: str,
                                         data: Any) -> Dict[str, Any]:
    """The blocking body of ``update_location_position_route`` — runs in the
    threadpool."""
    try:
        pos_x = data.get("pos_x")
        pos_z = data.get("pos_z")
        yaw_deg = data.get("yaw_deg")
        try:
            pos_x = None if pos_x is None else float(pos_x)
            pos_z = None if pos_z is None else float(pos_z)
            yaw_deg = None if yaw_deg is None else float(yaw_deg)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400,
                                detail="pos_x/pos_z must be numbers or null")

        loc = update_location_position(location_id, pos_x, pos_z, yaw_deg)
        if not loc:
            raise HTTPException(status_code=404, detail="Location not found")
        return {"status": "success", "location": without_marks(loc)}
    except HTTPException:
        raise
    except ValueError as e:
        # The model rejects non-finite values (NaN/Infinity pass the float()
        # above unharmed and would otherwise be persisted, after which every
        # worldmap response 500s under allow_nan=False). Nothing was written.
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# === Terrain types (seamless world) ===

@router.get("/terrain-types")
def get_terrain_types_route() -> Dict[str, Any]:
    """Effective terrain-type catalog (shared overlaid by world rows)."""
    from app.core import terrain_types
    catalog = terrain_types.effective_catalog()
    return {"types": sorted(catalog.values(), key=lambda t: t["kind"]),
            "sources": terrain_types.sources()}


@router.put("/terrain-types/{kind}")
async def put_terrain_type_route(kind: str, request: Request) -> Dict[str, Any]:
    """Create/replace the WORLD override of one terrain kind."""
    data = await request.json()
    return await asyncio.to_thread(_put_terrain_type_route_sync, kind, data)


def _put_terrain_type_route_sync(kind: str, data: Any) -> Dict[str, Any]:
    """The blocking body of ``put_terrain_type_route`` — runs in the
    threadpool."""
    from app.core import terrain_types
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    data["kind"] = kind
    try:
        return {"status": "success", "type": terrain_types.save_world_type(data)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/terrain-types/{kind}")
def delete_terrain_type_route(kind: str) -> Dict[str, Any]:
    """Remove the world override; a shared entry of the same kind returns."""
    from app.core import terrain_types
    if not terrain_types.delete_world_type(kind):
        raise HTTPException(status_code=404, detail="no world override")
    return {"status": "success"}


# === Walk bounds (seamless world) ===

@router.get("/walk-bounds")
def get_walk_bounds_route() -> Dict[str, Any]:
    """Current outer walkable world polygon (``walk.bounds``), or ``None``."""
    from app.core import walk_blockers
    return {"walk_bounds": walk_blockers.get_walk_bounds()}


@router.put("/walk-bounds")
async def put_walk_bounds_route(request: Request) -> Dict[str, Any]:
    """Set or clear (``null``) the outer walkable world polygon."""
    data = await request.json()
    return await asyncio.to_thread(_put_walk_bounds_route_sync, data)


def _put_walk_bounds_route_sync(data: Any) -> Dict[str, Any]:
    """The blocking body of ``put_walk_bounds_route`` — runs in the
    threadpool."""
    from app.core import walk_blockers
    if not isinstance(data, dict) or "walk_bounds" not in data:
        raise HTTPException(
            status_code=400,
            detail="Body must be an object with key 'walk_bounds'")
    try:
        saved = walk_blockers.set_walk_bounds(data["walk_bounds"])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "success", "walk_bounds": saved}


# === Enclosure check (seamless world, Harte Grenzen B4) ===

@router.get("/enclosure")
async def get_enclosure_route(
    x: float = Query(...),
    z: float = Query(...),
    min_x: Optional[float] = Query(None),
    min_z: Optional[float] = Query(None),
    max_x: Optional[float] = Query(None),
    max_z: Optional[float] = Query(None),
    walk_bounds: bool = Query(True),
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Check whether the walkable region around ``(x, z)`` is enclosed."""
    return await asyncio.to_thread(
        _get_enclosure_route_sync,
        x,
        z,
        min_x=min_x,
        min_z=min_z,
        max_x=max_x,
        max_z=max_z,
        walk_bounds=walk_bounds,
    )


def _get_enclosure_route_sync(
    x: float,
    z: float,
    min_x: Optional[float] = None,
    min_z: Optional[float] = None,
    max_x: Optional[float] = None,
    max_z: Optional[float] = None,
    walk_bounds: bool = True,
) -> Dict[str, Any]:
    """The blocking body of ``get_enclosure_route`` — runs in the threadpool."""
    from app.core import enclosure

    box_vals = (min_x, min_z, max_x, max_z)
    given = sum(v is not None for v in box_vals)
    if given == 0:
        bounds: Optional[Dict[str, float]] = None
    elif given == 4:
        assert min_x is not None and min_z is not None
        assert max_x is not None and max_z is not None
        bounds = {
            "min_x": min_x,
            "min_z": min_z,
            "max_x": max_x,
            "max_z": max_z,
        }
    else:
        raise HTTPException(
            status_code=400,
            detail="min_x, min_z, max_x and max_z must all be provided or all omitted",
        )
    try:
        return enclosure.check_enclosure(
            x, z, bounds=bounds, use_walk_bounds=walk_bounds
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# === Terrain areas (seamless world) ===

@router.get("/terrain-areas")
def get_terrain_areas_route() -> Dict[str, Any]:
    """All painted areas bottom-to-top, plus the change signature.

    A water area carries TWO ADDITIVE, server-computed fields alongside its
    authored ones (§ A16.3):

    * ``meta.water_level_effective`` — the mirror height a FLAT consumer draws
      one plane at. The author's ``meta.water_level`` may be unset ("auto
      (rim)"), and then this is what the bake derived; set it and the two are
      equal. On a flowing water it is the MID level of the profile.
    * ``meta.water_profile`` — the whole mirror as a function of the place
      (W1, W4a): ``{level_up, level_down, flow_dir_deg, axis_x, axis_z, dir_x,
      dir_z, s_min, s_max, axis}``. ``axis`` is the TRUTH — the knots
      ``[x, z, s, level]`` of the flow polyline in flow order, one for still
      water, two for a straight river, and for a river drawn with the line tool
      one wherever its mirror BENDS (W5b: the line is sampled every
      ``heightfield.WATER_AXIS_STEP_M`` and simplified back down, so the count
      follows the ground and not the author's clicks) — and the nine numbers
      beside it are the best single tilted plane through its ends. This is how a
      client evaluates
      the mirror per vertex (``heightfield.water_level_at``). Still water ships
      it too, with both levels equal and ``flow_dir_deg: null``.

    Both are output only and are never written back into the authored fields.

    The scatter and along entries carry the PROP FACTS the 3D client's
    ``/play/terrain`` carries too (``terrain.with_scatter_props``: ``variants``,
    ``model_variants``, ``prop_height_m``, …) — payload only, never stored.
    The editor's "Props from above" view draws every previewed instance as
    its mesh at the prop's real height, and the mesh and the height are
    facts about the prop the editor must not guess; ``terrain_sig`` already
    hashes the enriched block. The editor strips them before a write
    (``stripScatterEnrichment``), and the sanitizer would drop them anyway.
    """
    from app.core.heightfield import with_effective_water_level
    from app.models import terrain
    return {"areas": with_effective_water_level(
                terrain.with_scatter_props(terrain.list_areas())),
            "sig": terrain.terrain_sig()}


def _save_terrain_area(data: Dict[str, Any],
                       must_exist: bool = False) -> Dict[str, Any]:
    """Sanitize + persist ONE painted area — blocking, runs in the threadpool.

    NO LOCK, deliberately, and for the same reason ``delete_terrain_area_route``
    next door needs none: every thread gets its own SQLite connection
    (``core/db.get_connection``), the model wraps its write in one transaction,
    and WAL + ``busy_timeout`` settle two writers. Painting is an editor action
    of a single admin anyway — this is about not blocking the event loop while
    the outline is sanitized and written, not about concurrent painters.

    ``must_exist`` is what the PUT adds to the POST: the write replaces a
    stored area or answers 404, and the model decides that inside the write
    itself (``core.bulk_edit.GoneError``).
    """
    from app.core.bulk_edit import GoneError
    from app.models import terrain
    try:
        return {"status": "success",
                "area": terrain.save_area(data, must_exist=must_exist)}
    except GoneError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/terrain-areas")
async def post_terrain_area_route(request: Request) -> Dict[str, Any]:
    """Paint a new area; the id is assigned by the server."""
    import asyncio
    data = await request.json()
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    data.pop("id", None)
    return await asyncio.to_thread(_save_terrain_area, data)


def _bulk_body(data: Any) -> Dict[str, Any]:
    """The two lists of a bulk body, checked once for all three routes."""
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    return data


# DECLARED BEFORE THE ``/{area_id}`` ROUTE BELOW, and that is not cosmetic:
# FastAPI matches in declaration order, so a later "/bulk" would be swallowed
# by the singular PUT as an area with the id "bulk". The same holds for the
# height and prop batches further down.
@router.put("/terrain-areas/bulk")
async def put_terrain_areas_bulk_route(request: Request) -> Dict[str, Any]:
    """Save a WHOLE map edit at once (plan ``plan-map-save-batch.md``).

    Body ``{upserts: [...], deletes: [{id, updated_at}]}``. An upsert is the
    same object the singular PUT/POST takes, plus two transport keys: the
    ``updated_at`` the editor loaded (optimistic concurrency) and, for an
    object that does not exist yet, a client-side ``temp_id`` instead of an
    ``id`` — the server mints the real one and names both in the answer.

    ALWAYS 200, even when parts were refused: the request as a whole succeeded
    and ``rejected`` says per object why (``core.bulk_edit``). The editor keeps
    exactly those in its buffer and adopts the rest.

    One transaction, one water model, one signature move — see
    ``terrain.save_areas_bulk`` for why each of the three matters.
    """
    data = _bulk_body(await request.json())
    return await asyncio.to_thread(_put_terrain_areas_bulk_sync, data)


def _put_terrain_areas_bulk_sync(data: Dict[str, Any]) -> Dict[str, Any]:
    """The blocking body of ``put_terrain_areas_bulk_route``."""
    from app.models import terrain
    result = terrain.save_areas_bulk(data.get("upserts"), data.get("deletes"))
    return {"status": "success", **result}


def _put_terrain_area(area_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """The replacing write of ``put_terrain_area_route``."""
    data["id"] = area_id
    return _save_terrain_area(data, must_exist=True)


@router.put("/terrain-areas/{area_id}")
async def put_terrain_area_route(area_id: str, request: Request) -> Dict[str, Any]:
    """Replace one EXISTING area (kind, outline, z_order, meta); 404 otherwise.

    The store is an upsert, so without this rule a PUT on an unknown id would
    silently create the area — and a client repeating a stale PUT would bring a
    just-deleted area back. Creating is POST's job (which assigns the id).

    THE WRITE DECIDES, not a lookup before it (``core.bulk_edit.GoneError``):
    this route runs in the threadpool, so a DELETE fits between a check and an
    upsert — and the upsert would then resurrect exactly the area the DELETE
    removed. The batch route refuses the same case per object as
    ``REASON_GONE``; one rule, two shapes.
    """
    import asyncio
    data = await request.json()
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    return await asyncio.to_thread(_put_terrain_area, area_id, data)


@router.delete("/terrain-areas/{area_id}")
def delete_terrain_area_route(area_id: str) -> Dict[str, Any]:
    """Erase one painted area."""
    from app.models import terrain
    if not terrain.delete_area(area_id):
        raise HTTPException(status_code=404, detail="terrain area not found")
    return {"status": "success"}


# === World props (single authored props on the world plane) ===
#
# The CRUD shape of the terrain areas next door, and deliberately a SECOND set
# of routes rather than a flag on those: a painted area says how DENSELY a
# ground grows things, a world prop says "this prop, at this point, turned this
# way" (§ A9a; optional walk-blocking via ``blocks``).

@router.get("/world-props")
def get_world_props_route() -> Dict[str, Any]:
    """Every placement for the map editor, plus the two cap numbers.

    Each row carries the library ``name`` of its prop, ``prop_blocks`` (the
    prop library's own ``blocks`` boolean so an unset ``blocks: null`` placement
    shows what it inherits) and ``missing``: a
    placement whose prop was deleted renders nothing and cannot be repaired —
    the editor is where it becomes visible instead of silently occupying a
    slot of the cap.

    The VARIANT picker is fed from here and looks nothing up a second time
    (2026-08-24): ``variant_count`` is how many meshes there are to choose
    from, ``variant_indices`` the STORE index behind each of those positions
    (so the editor's label reads like the prop page's variant chip), and
    ``variant_auto`` what the hash of ``world_props.resolved_variant`` picks
    for THIS placement — the label behind "Auto". The variant a placement
    really shows is ``variant`` when it is set and ``variant_auto`` otherwise:
    the one server rule, handed out as a number, never recomputed on a client.
    ``variant_auto`` is deliberately the AUTO pick and not the resolved one, so
    an unsaved draft that switches the picker back to "Auto" can name the mesh
    it will land on without waiting for the save.

    ``prop_boxes`` is the same block ``GET /play/terrain`` serves the 3D client
    (§ A9b), out of the same one function: the ground each placement occupies,
    which the map editor's scatter preview keeps clear exactly as the client
    does. ``blocker_boxes`` carries the ``src == "prop"`` boxes from
    :func:`app.core.walk_blockers.snapshot` (placements that effectively block
    walking, location interiors included, without the scatter margin). Both
    ride on this answer and not on the terrain because THIS is what
    the editor refetches after every prop write — the preview around a moved
    bench is right in the same breath the bench moves."""
    from app.core import props as prop_store
    from app.core import walk_blockers
    from app.models import world_props
    facts: Dict[str, Dict[str, Any]] = {}
    rows = world_props.list_world_props()
    payload = {r["id"]: r for r in world_props.payload_rows()}
    from app.core import building_props, motion_props
    for row in rows:
        pid = row["prop_id"]
        if pid not in facts:
            meta = prop_store.read_sidecar(pid)
            built = building_props.of_meta(meta)
            # The STORE index of every published position, in payload order —
            # the two index spaces of § B2's addendum meet in the picker, and
            # the editor must not guess which is which.
            stores = ([int(e.get("variant") or 0)
                       for e in prop_store.active_variant_tiers(pid)]
                      if meta else [])
            facts[pid] = {
                "name": str(meta.get("name") or "") if meta else "",
                # How many meshes there are to CHOOSE from — the editor offers
                # exactly that many indices instead of holding a ceiling of
                # its own (`prop_variant_max` is configurable).
                "variants": len(stores),
                "stores": stores,
                "blocks": bool(meta.get(prop_store.BLOCKS_KEY)) if meta else False,
                "shelter": bool(meta.get(prop_store.SHELTER_KEY)) if meta else False,
                "motion": motion_props.moves(pid),
                "building": {"kind": built["spec"]["kind"], "state": built["state"],
                             "text": building_props.describe(pid),
                             "outline": building_props.outline_of(built["spec"])} if built else None,
            }
        if facts[pid]["building"]:
            row["building_info"] = facts[pid]["building"]
        for key in ("light", "water"):
            if payload.get(row["id"], {}).get(key):
                row[key] = payload[row["id"]][key]
        row["name"] = facts[pid]["name"]
        row["variant_count"] = facts[pid]["variants"]
        row["variant_indices"] = facts[pid]["stores"]
        row["variant_auto"] = world_props.resolved_variant(
            row["id"], None, facts[pid]["variants"])
        row["prop_blocks"] = facts[pid]["blocks"]
        row["prop_shelter"] = facts[pid]["shelter"]
        row["prop_motion_text"] = facts[pid]["motion"]
        row["missing"] = not facts[pid]["name"]
    blocker_boxes = [dict(b) for b in walk_blockers.snapshot()["boxes"]
                     if b.get("src") == "prop"]
    return {"world_props": rows, "count": len(rows),
            # ``{id: updated_at}`` — the batch save's version tokens, beside
            # the rows for the reason the height route states.
            "stamps": world_props.world_prop_stamps(),
            "prop_boxes": world_props.prop_boxes(),
            "blocker_boxes": blocker_boxes,
            "max": world_props.MAX_WORLD_PROPS,
            "warn_at": world_props.WARN_WORLD_PROPS,
            "sig": world_props.world_props_sig()}


@router.post("/world-props")
async def post_world_prop_route(request: Request) -> Dict[str, Any]:
    """Place a new prop; the id is assigned by the server. 400 at the cap."""
    data = await request.json()
    return await asyncio.to_thread(_post_world_prop_route_sync, data)


def _post_world_prop_route_sync(data: Any) -> Dict[str, Any]:
    """The blocking body of ``post_world_prop_route`` — runs in the
    threadpool."""
    from app.models import world_props
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    data.pop("id", None)
    try:
        return {"status": "success",
                "world_prop": world_props.save_world_prop(data)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── World lights (Paket 3, ` A9c): lights without a model on the world plane ──

def _check_world_light_body(data: Any) -> Dict[str, Any]:
    """The STRICT editor check: a value out of range is a 400, never clamped."""
    from app.core import light_spec
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        light_spec.check_fields(data.get("light"), path="light")
        if data.get("height_m") is not None:
            light_spec.check_number("height_m", data["height_m"])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return data


@router.get("/world-lights")
def get_world_lights_route() -> Dict[str, Any]:
    """Every light without a model on the world plane (the editor's list)."""
    from app.models import world_lights
    rows = world_lights.list_world_lights()
    return {"world_lights": rows, "count": len(rows), "max": world_lights.MAX_WORLD_LIGHTS}


@router.post("/world-lights")
def post_world_light_route(data: Dict[str, Any]) -> Dict[str, Any]:
    """Place a new world light; the id is assigned by the server. 400 at the cap."""
    from app.models import world_lights
    data = _check_world_light_body(data)
    data.pop("id", None)
    try:
        return {"status": "success", "world_light": world_lights.save_world_light(data)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.put("/world-lights/{light_id}")
def put_world_light_route(light_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Replace one EXISTING world light; 404 otherwise (creating is POST's job)."""
    from app.core.bulk_edit import GoneError
    from app.models import world_lights
    data = _check_world_light_body(data)
    data["id"] = light_id
    try:
        return {"status": "success",
                "world_light": world_lights.save_world_light(data, must_exist=True)}
    except GoneError:
        raise HTTPException(status_code=404, detail="World light not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/world-lights/{light_id}")
def delete_world_light_route(light_id: str) -> Dict[str, Any]:
    from app.models import world_lights
    if not world_lights.delete_world_light(light_id):
        raise HTTPException(status_code=404, detail="World light not found")
    return {"status": "success"}


# ── Moving scenery that is no prop (Paket 6): viaducts, train lines, flight paths ──

@router.get("/scenery")
def get_scenery_route() -> Dict[str, Any]:
    """Every viaduct, train line and flight path, plus the finished geometry the map draws."""
    from app.core import flight, viaduct
    from app.models import scenery
    words = {"viaduct": viaduct.describe_viaduct, "train_line": viaduct.describe_train,
             "flight_path": flight.describe_flight}
    return {"scenery": [{**row, "text": words[row["kind"]](row["spec"])} for row in scenery.list_scenery()],
            "viaducts": scenery.viaduct_rows(), "flights": scenery.flight_rows(), "limits": viaduct.LIMITS}


def _save_scenery(row: Any, must_exist: bool) -> Dict[str, Any]:
    from app.core.bulk_edit import GoneError
    from app.models import scenery
    if not isinstance(row, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        return {"status": "success", "scenery": scenery.save_scenery(row, must_exist=must_exist)}
    except GoneError:
        raise HTTPException(status_code=404, detail="It was removed meanwhile")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/scenery")
def post_scenery_route(data: Dict[str, Any]) -> Dict[str, Any]:
    """Create one: ``{kind, spec, label?}``; the id is the server's."""
    return _save_scenery({**data, "id": None}, must_exist=False)


@router.put("/scenery/{ident}")
def put_scenery_route(ident: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Replace spec and label of an existing one; its kind stays."""
    return _save_scenery({**data, "id": ident}, must_exist=True)


@router.delete("/scenery/{ident}")
def delete_scenery_route(ident: str, with_lines: bool = False) -> Dict[str, Any]:
    """Remove one; a viaduct takes its train lines along only with ``with_lines`` (else 409)."""
    from app.models import scenery
    try:
        if not scenery.delete_scenery(ident, with_lines=with_lines):
            raise HTTPException(status_code=404, detail="Not found")
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"status": "success"}


@router.put("/world-props/bulk")
async def put_world_props_bulk_route(request: Request) -> Dict[str, Any]:
    """Save a whole placement edit at once — the world-prop twin of
    ``PUT /world/terrain-areas/bulk``; same body, same per-object refusals,
    same "always 200".

    The CAP is met against the world the batch leaves behind, so swapping ten
    props for ten others fits even at the ceiling.
    """
    data = _bulk_body(await request.json())
    return await asyncio.to_thread(_put_world_props_bulk_sync, data)


def _put_world_props_bulk_sync(data: Dict[str, Any]) -> Dict[str, Any]:
    """The blocking body of ``put_world_props_bulk_route``."""
    from app.models import world_props
    result = world_props.save_world_props_bulk(data.get("upserts"),
                                               data.get("deletes"))
    if data.get("deletes"):
        from app.core import building_props
        building_props.sweep_idle()
    return {"status": "success", **result}


@router.put("/world-props/{placement_id}")
async def put_world_prop_route(placement_id: str,
                               request: Request) -> Dict[str, Any]:
    """Replace one EXISTING placement (prop, point, yaw, lift, variant); 404
    otherwise.

    The store is an upsert, so without this rule a PUT on an unknown id would
    silently create the placement — and a client repeating a stale PUT would
    bring a just-deleted one back. Creating is POST's job (which assigns the
    id and is the only path that meets the cap).

    The WRITE decides, not a lookup before it — see the terrain twin above for
    why a check-then-write is a race in the threadpool."""
    data = await request.json()
    return await asyncio.to_thread(_put_world_prop_route_sync, placement_id,
                                   data)


def _put_world_prop_route_sync(placement_id: str, data: Any) -> Dict[str, Any]:
    """The blocking body of ``put_world_prop_route`` — runs in the
    threadpool."""
    from app.core.bulk_edit import GoneError
    from app.models import world_props
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    data["id"] = placement_id
    try:
        return {"status": "success",
                "world_prop": world_props.save_world_prop(data,
                                                          must_exist=True)}
    except GoneError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/world-props/{placement_id}")
def delete_world_prop_route(placement_id: str) -> Dict[str, Any]:
    """Remove one placement."""
    from app.models import world_props
    if not world_props.delete_world_prop(placement_id):
        raise HTTPException(status_code=404, detail="world prop not found")
    from app.core import building_props
    building_props.sweep_idle()
    return {"status": "success"}


# ── Backdrop buildings (Paket 5): world props whose model is a building ──

@router.get("/buildings")
def get_buildings_route() -> Dict[str, Any]:
    """What the building dialog offers, and how many hulls are still rough."""
    from app.core import building_props, stack_mesh
    from app.core.hull_styles import load_styles
    rows = building_props.placed()
    return {"styles": [{"id": key, "name": style.get("name") or key,
                        "roof_forms": (style.get("roof") or {}).get("forms") or ["flat"]}
                       for key, style in load_styles().items()],
            "modules": {key: list(size) for key, size in stack_mesh.MODULES.items()},
            "limits": {"storeys": building_props.STOREYS, "side_m": building_props.SIDE_M, "gap_m": stack_mesh.GAP_M,
                       **stack_mesh.LIMITS},
            "count": len(rows), "rough": sum(1 for r in rows if r["state"] == "rough"),
            "pending": len(building_props.pending())}


@router.get("/media/missing")
def get_missing_media_route(user=Depends(require_admin)) -> Dict[str, Any]:
    """How many places still lack pictures or their hull."""
    from app.core import missing_media
    return missing_media.summary()


@router.post("/media/missing")
def post_missing_media_route() -> Dict[str, Any]:
    """Render what the places lack, on the World Dev media lane. Refused while a
    run is open: its Discard could not tell these pictures from its own."""
    from app.core import missing_media, world_dev_runs
    from app.imagegen.base import media_generation_enabled
    if world_dev_runs.open_run():
        raise HTTPException(status_code=409, detail="A World Dev run is open - accept or discard it first")
    if not media_generation_enabled():
        raise HTTPException(status_code=409, detail="Media generation is switched off")
    return {"status": "success", "queued": missing_media.request()}


@router.post("/buildings/full")
def post_buildings_full_route() -> Dict[str, Any]:
    """Build the full hull of every building that is still a rough box."""
    from app.blender import runner
    from app.core import building_props
    if not runner.is_available():
        raise HTTPException(status_code=409, detail="Blender is not available on this server")
    return {"status": "success",
            "queued": len(building_props.request_full([r["row"]["prop_id"] for r in building_props.placed()], by_hand=True))}


def _placed_building(placement_id: str) -> Dict[str, Any]:
    from app.core import building_props
    found = next((r for r in building_props.placed() if r["row"]["id"] == placement_id), None)
    if not found:
        raise HTTPException(status_code=404, detail="Building not found")
    return found


@router.get("/buildings/{placement_id}")
def get_building_route(placement_id: str) -> Dict[str, Any]:
    from app.core import building_props
    found = _placed_building(placement_id)
    return {"spec": {k: v for k, v in found["spec"].items() if k != "clear"}, "state": found["state"],
            "text": building_props.describe(found["row"]["prop_id"]),
            "row": found["row"], **(found["row"].get("building") or {})}


@router.get("/buildings/{placement_id}/walls")
def get_building_walls_route(placement_id: str) -> Dict[str, Any]:
    """The walls of a backdrop building and how its signs hang."""
    from app.core import building_props, facade_signs
    found = _placed_building(placement_id)
    return facade_signs.report_of((found["row"].get("building") or {}).get("signs") or [],
                                  building_props.shell(found["spec"]), found["row"]["yaw_deg"])


def _save_building(data: Dict[str, Any], placement_id: Optional[str] = None) -> Dict[str, Any]:
    from app.core import building_props
    from app.core.bulk_edit import GoneError
    try:
        return {"status": "success", "world_prop": building_props.save(data, placement_id)}
    except GoneError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/buildings")
def post_building_route(data: Dict[str, Any]) -> Dict[str, Any]:
    """Put up a backdrop building or a stack."""
    return _save_building(data)


@router.put("/buildings/{placement_id}")
def put_building_route(placement_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    _placed_building(placement_id)
    return _save_building(data, placement_id)


# === Height areas (world relief, E8) ===
#
# The same CRUD shape as the terrain areas next door — and deliberately a
# SECOND set of routes rather than a flag on those: a height area carries no
# kind, no layer and no scatter, and the ground under a painted meadow may
# well rise. Mixing the two would put passability questions and height
# questions into one body where every write has to say something about both.

#
# THE GRID STEP TRAVELS WITH EVERY ONE OF THEM (finding 14, 2026-08-13). It is
# not authored anywhere: the raster doubles it until the world's whole painted
# extent fits inside the point budget, so a single hill drawn far out coarsens
# the relief everywhere — measured live, a 16 160 × 5 876 m union box forced 4 m
# to 32 m and wiped out a forest's 8…12 m micro-relief, with nothing on screen
# to connect the two. The editor shows the current step and warns when a save
# moves it, and BOTH numbers come from here (``heightfield.current_step_m``)
# rather than from a second implementation of the doubling in the client.

@router.get("/height-areas")
def get_height_areas_route() -> Dict[str, Any]:
    """All authored height areas, the change signature, the grid steps and the
    two walk limits.

    The limits ride along because every editor that shows a relief number has
    to say what it COSTS, and both halves of that sentence are server settings:
    an amplitude is harmless until ``tan(max_slope_deg) · tile_step_m`` is
    exceeded. They are the same two values ``/play/worldmap`` carries, out of
    the same ``core.relief`` getters — sending them here spares the terrain
    editor a second, far heavier fetch of the whole map for two floats.
    """
    from app.core.heightfield import (DEFAULT_STEP_M, TILE_STEP_M,
                                      current_step_m)
    from app.core.relief import get_max_slope_deg, get_max_step_height_m
    from app.models import heightfield
    return {"areas": heightfield.list_height_areas(),
            "sig": heightfield.height_sig(),
            # The VERSION TOKEN of every area, ``{id: updated_at}``. The map
            # editor writes a local draft and saves it in one batch, and each
            # buffered change carries the stamp it was loaded with — that is
            # what lets the batch refuse exactly the objects somebody else
            # moved in the meantime instead of overwriting them
            # (``core.bulk_edit``). It rides beside the areas rather than
            # inside them so ``height_sig`` never sees it: a re-save that
            # changes no ground must not re-raster every client's relief.
            "stamps": heightfield.height_area_stamps(),
            "step_m": current_step_m(),
            # The finest the OVERVIEW gets, so the editor can say "coarser than
            # normal" without a constant of its own.
            "default_step_m": DEFAULT_STEP_M,
            # …and the step of the TILES, which is a different number since
            # 2026-08-14. The editor needs it for the one authoring limit that
            # hangs on a cell width: the ramp around a levelling footprint is
            # ONE CELL wide (§ A16.1), so the rim it can bridge is
            # tan(max_slope_deg) · tile_step_m — 1,68 m at the defaults. That
            # sentence must not carry a constant of its own either; the number
            # halved the day the tiles did, and a pinned 3,36 would have gone
            # on promising twice the climb.
            "tile_step_m": TILE_STEP_M,
            # The walk gate, so the editor can turn an amplitude into "this
            # becomes unwalkable" instead of just showing a number.
            "max_slope_deg": get_max_slope_deg(),
            "max_step_height_m": get_max_step_height_m()}


@router.post("/height-areas")
async def post_height_area_route(request: Request) -> Dict[str, Any]:
    """Draw a new height area; the id is assigned by the server.

    Answers the grid step the world has AFTERWARDS: the write re-rasters
    synchronously (``models.heightfield._invalidate``), so this is the real new
    step and not a forecast — the editor compares it with the one it held and
    says out loud when the drawing just coarsened the world.
    """
    data = await request.json()
    return await asyncio.to_thread(_post_height_area_route_sync, data)


def _post_height_area_route_sync(data: Any) -> Dict[str, Any]:
    """The blocking body of ``post_height_area_route`` — runs in the
    threadpool."""
    from app.core.heightfield import current_step_m
    from app.models import heightfield
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    data.pop("id", None)
    try:
        area = heightfield.save_height_area(data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "success", "area": area, "step_m": current_step_m()}


@router.put("/height-areas/bulk")
async def put_height_areas_bulk_route(request: Request) -> Dict[str, Any]:
    """Save a whole relief edit at once — the height twin of
    ``PUT /world/terrain-areas/bulk``; same body, same per-object refusals,
    same "always 200".

    Answers ``step_m`` like the singular writes do: the batch re-rasters ONCE
    at its end, so this is the step the world really has afterwards — and the
    one warning about a coarsened grid the editor now shows per save instead
    of per brush stroke.
    """
    data = _bulk_body(await request.json())
    return await asyncio.to_thread(_put_height_areas_bulk_sync, data)


def _put_height_areas_bulk_sync(data: Dict[str, Any]) -> Dict[str, Any]:
    """The blocking body of ``put_height_areas_bulk_route``."""
    from app.core.heightfield import current_step_m
    from app.models import heightfield
    result = heightfield.save_height_areas_bulk(data.get("upserts"),
                                                data.get("deletes"))
    return {"status": "success", "step_m": current_step_m(), **result}


@router.put("/height-areas/{area_id}")
async def put_height_area_route(area_id: str, request: Request) -> Dict[str, Any]:
    """Replace one EXISTING height area (outline, height, falloff, meta).

    404 on an unknown id, for the reason the terrain route has it: the store is
    an upsert, so a repeated stale PUT would otherwise raise a deleted hill
    from the dead under its old id — and the WRITE decides that, not a lookup
    before it (``core.bulk_edit.GoneError``), because a check-then-write leaves
    a DELETE exactly the window it needs.

    Carries ``step_m`` like the POST does — dragging one vertex 8 km east
    coarsens the world's grid exactly as drawing a new area there would.
    """
    data = await request.json()
    return await asyncio.to_thread(_put_height_area_route_sync, area_id, data)


def _put_height_area_route_sync(area_id: str, data: Any) -> Dict[str, Any]:
    """The blocking body of ``put_height_area_route`` — runs in the
    threadpool."""
    from app.core.bulk_edit import GoneError
    from app.core.heightfield import current_step_m
    from app.models import heightfield
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    data["id"] = area_id
    try:
        area = heightfield.save_height_area(data, must_exist=True)
    except GoneError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "success", "area": area, "step_m": current_step_m()}


@router.delete("/height-areas/{area_id}")
def delete_height_area_route(area_id: str) -> Dict[str, Any]:
    """Erase one height area — the ground there falls back to the flat world."""
    from app.models import heightfield
    if not heightfield.delete_height_area(area_id):
        raise HTTPException(status_code=404, detail="height area not found")
    return {"status": "success"}


@router.delete("/locations/{location_id}")
def delete_location_route(
    location_id: str,
    character_name: str = Query("", alias="agent_name")
) -> Dict[str, Any]:
    """Deletes the one location with this ID."""
    if delete_location(location_id):
        return {"status": "success", "deleted": location_id}
    raise HTTPException(status_code=404, detail="Location not found")


# ── Location 3D building model (AV3D-9) ──
# ONE unrigged GLB per location, keyed by the gallery owner (clones share it).
# Source is a gallery image of type "building-<view>"; generation goes through
# the mesh backend (rig "none") on the queue channel. Auth matches the other
# location-content routes (create/update/delete) — no separate admin gate.
# The size ceiling for every model upload is upload_limits.MODEL_UPLOAD_MAX_BYTES.


@router.get("/locations/{location_id}/model3d/status")
def location_model3d_status(location_id: str) -> Dict[str, Any]:
    """Building-model status: {exists, pending, meta, backends, default,
    shrink_backends}. ``backends`` = the available rig-'none' img2mesh
    backends; ``default`` = what the "mesh_building" chain of the image
    routing resolves to right now;
    ``shrink_backends`` = the mesh→mesh aliases behind "Create low variant"
    (empty = none configured)."""
    from app.core.location_model3d import get_building_info
    if not get_location_by_id(location_id):
        raise HTTPException(status_code=404, detail="Location not found")
    return get_building_info(location_id)


def _mesh_int(val) -> int:
    """Optional per-run mesh override from a JSON body (0/invalid = unset)."""
    try:
        return max(0, int(float(val)))
    except (TypeError, ValueError):
        return 0


def _mesh_lod(data: Dict[str, Any], key: str = "lod_faces") -> Any:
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
        return [n for n in (_mesh_int(v) for v in raw) if n]
    return _mesh_int(raw) or []


def _tier(val) -> str:
    """Requested resolution tier from a body/form field ('' = the default
    tier). Unknown names are not rejected — the store answers with what it
    has (plan-3d-lod-und-betreten.md)."""
    from app.core.model_store import DEFAULT_TIER, normalize_tier
    return normalize_tier(val) or DEFAULT_TIER


def _view_args(data: Dict[str, Any]) -> Tuple[str, bool, Optional[int], List[str]]:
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


@router.post("/locations/{location_id}/model3d/generate")
async def location_model3d_generate(location_id: str, request: Request) -> Dict[str, Any]:
    """Generate the location's 3D building model from a gallery image
    (body: {source_image, backend?, face_num?, texture_size?, tier?,
    lod_faces?, view_images?: {back?, left?, right?}, once?}). The view images are
    further gallery files of the location, handed to a multi-view alias
    beside the front. ``tier`` says which resolution slot the result fills
    (default ``full``); ``lod_faces`` additionally asks the alias to bake a
    reduced stage in the SAME job, which lands as the ``low`` variant.
    Background job — poll status for pending. With ``once`` a second request
    for the running job is a 409."""
    data = await request.json()
    return await asyncio.to_thread(_location_model3d_generate_sync,
                                   location_id, data)


def _view_images_body(location_id: str, data: Dict[str, Any]) -> Dict[str, str]:
    """``view_images`` of a mesh request: ``{back|left|right: <gallery file>}``,
    each checked for path escapes and existence (400 otherwise). ``{}``
    when the body names none."""
    raw_views = data.get("view_images") or {}
    if not isinstance(raw_views, dict):
        raise HTTPException(status_code=400, detail="view_images must be an object")
    from app.core.view_prompts import EXTRA_VIEWS
    view_images: Dict[str, str] = {}
    for view in EXTRA_VIEWS:
        name = str(raw_views.get(view) or "").strip()
        if not name:
            continue
        if "/" in name or ".." in name:
            raise HTTPException(status_code=400, detail=f"bad view image name for {view}")
        if not (get_gallery_dir(location_id) / name).exists():
            raise HTTPException(status_code=400,
                                detail=f"view image for {view} not found: {name}")
        view_images[view] = name
    return view_images


def _location_model3d_generate_sync(location_id: str,
                                    data: Any) -> Dict[str, Any]:
    """The blocking body of ``location_model3d_generate`` — runs in the
    threadpool."""
    from app.core.location_model3d import trigger_generation
    if not get_location_by_id(location_id):
        raise HTTPException(status_code=404, detail="Location not found")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    source_image = str(data.get("source_image") or "").strip()
    if not source_image:
        raise HTTPException(status_code=400,
                            detail="source_image required (a building gallery image of the location)")
    backend = str(data.get("backend") or "").strip()
    if backend:
        # An explicit pick is answered here, not lost in the background job
        # (the rig check stays in generate_mesh).
        require_explicit_backend(backend, media="mesh")
    if not trigger_generation(location_id, source_image=source_image,
                              backend_glob=backend,
                              face_num=_mesh_int(data.get("face_num")) or None,
                              texture_size=_mesh_int(data.get("texture_size")) or None,
                              tier=_tier(data.get("tier")),
                              lod_faces=_mesh_int(data.get("lod_faces")) or None,
                              view_images=_view_images_body(location_id, data) or None):
        if data.get("once"):
            raise HTTPException(status_code=409, detail=BEING_MADE)
        return {"status": "already_running"}
    return {"status": "generating"}


def _shrink_body(data: Any) -> Dict[str, Any]:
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
            "face_num": _mesh_int(data.get("face_num")) or None,
            "texture_size": _mesh_int(data.get("texture_size")) or None}


def _shrink_start(trigger, *args: Any, **kwargs: Any) -> Dict[str, Any]:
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


def _lod_result(build, *args: Any, ratio: float = 0.0,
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


@router.post("/locations/{location_id}/model3d/shrink")
async def location_model3d_shrink(location_id: str, request: Request) -> Dict[str, Any]:
    """Reduce a STORED building model to a low variant (body: {file, backend?,
    face_num?, texture_size?}) via a mesh→mesh backend. The result is a NEW
    gallery file, always selected for tier ``low``. Background job — poll
    status for pending. A source mesh without UVs/texture answers 400 with
    the reason (it can never be reduced)."""
    from app.core.location_model3d import model_file_path, trigger_shrink
    if not get_location_by_id(location_id):
        raise HTTPException(status_code=404, detail="Location not found")
    body = _shrink_body(await request.json())
    if not model_file_path(location_id, body["source_file"]):
        raise HTTPException(status_code=404, detail="Model not found")
    return _shrink_start(trigger_shrink, location_id, **body)


@router.post("/locations/{location_id}/model3d/lod")
def location_model3d_lod(location_id: str, ratio: float = 0) -> Dict[str, Any]:
    """Build the location's distance mesh from its full building model on the
    CPU (Blender Decimate) — the "Build distance mesh" button.

    ``ratio`` is the target fraction of the triangle count (default: the
    configured one for buildings). The result is a NEW gallery file selected
    as ``low``; an existing low model stays stored and can be selected back."""
    from app.core.location_model3d import build_low_tier
    if not get_location_by_id(location_id):
        raise HTTPException(status_code=404, detail="Location not found")
    return _lod_result(build_low_tier, location_id, "", ratio=ratio,
                       kind="building")


@router.post("/locations/{location_id}/model3d/upload")
async def location_model3d_upload(location_id: str, request: Request) -> Dict[str, Any]:
    """Upload a GLB as the location's building model (validated as an unrigged
    GLB with an embedded texture; force=1 stores despite validation errors)."""
    from app.core.location_model3d import save_uploaded_building
    from app.core.model_validate import validate_static_glb
    if not get_location_by_id(location_id):
        raise HTTPException(status_code=404, detail="Location not found")
    guard_content_length(request, max_bytes=MODEL_UPLOAD_MAX_BYTES,
                         what="Building model")
    form = await request.form()
    file = form.get("file")
    if not file:
        raise HTTPException(status_code=400, detail="No file uploaded")
    if not (file.filename or "").lower().endswith(".glb"):
        raise HTTPException(status_code=400,
                            detail="Building models must be a GLB (embedded texture, no rig)")
    contents = await read_upload_capped(file, max_bytes=MODEL_UPLOAD_MAX_BYTES,
                                        what="Building model")
    result = validate_static_glb(contents)
    force = str(form.get("force") or "").strip().lower() in ("1", "true", "yes")
    if not result["ok"] and not force:
        raise HTTPException(status_code=422, detail={
            "reason": "invalid_model",
            "errors": result["errors"],
            "warnings": result["warnings"],
        })
    meta = save_uploaded_building(location_id, contents,
                                  source_image=str(form.get("source_image") or ""),
                                  tier=_tier(form.get("tier")))
    return {"status": "success", **meta, "warnings": result["warnings"]}


# Building hull proposals and explicit generation.

_HULL_NO_OUTLINE = "This location has no building outline — draw one in the floor plan editor first."


def _hull_check_result(result: Dict[str, Any]) -> None:
    """Map hull domain failures to the admin HTTP contract."""
    if result.get("ok", True):
        return
    error = result.get("error")
    if error == "not_found":
        raise HTTPException(status_code=404, detail="Location not found")
    if error == "no_outline":
        raise HTTPException(status_code=409, detail=_HULL_NO_OUTLINE)
    raise HTTPException(status_code=400, detail=str(error))


def _hull_style_list() -> List[Dict[str, Any]]:
    """Return fresh style documents including ids and their storage origin."""
    from app.core.hull_styles import load_styles
    return [{"id": key, **style} for key, style in load_styles().items()]


@router.get("/locations/{location_id}/hull")
def location_hull_status(location_id: str) -> Dict[str, Any]:
    """Report hull selection, staleness, pending state and available styles."""
    from app.core.hull_model import hull_status
    result = hull_status(location_id)
    if result.get("error") == "not_found":
        _hull_check_result(result)
    return {**result, "styles": _hull_style_list()}


@router.get("/locations/{location_id}/walls")
def location_walls(location_id: str) -> Dict[str, Any]:
    """The building's outer walls and how its facade signs hang (Paket 5)."""
    from app.core import facade_signs
    loc = get_location_by_id(location_id)
    if not loc:
        raise HTTPException(status_code=404, detail="Location not found")
    return facade_signs.report(loc)


@router.post("/locations/{location_id}/building-assistant/propose")
async def location_building_propose(location_id: str, request: Request) -> Dict[str, Any]:
    """Preview a building design without writing any world data."""
    from app.core.building_assistant import propose
    if not await asyncio.to_thread(get_location_by_id, location_id):
        raise HTTPException(status_code=404, detail="Location not found")
    try:
        data = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Body must be a JSON object")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object")
    text = data.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        raise HTTPException(status_code=400, detail="text must contain 1–2000 characters")
    if (not isinstance(data.get("style", ""), str)
            or not isinstance(data.get("revision", ""), str)
            or (data.get("previous") is not None and not isinstance(data["previous"], dict))):
        raise HTTPException(status_code=400, detail="Invalid style, previous or revision")
    return await asyncio.to_thread(propose, location_id, text.strip(),
                                   style=data.get("style", ""),
                                   previous=data.get("previous"),
                                   revision=data.get("revision", ""))


@router.post("/locations/{location_id}/building-assistant/apply")
async def location_building_apply(location_id: str, request: Request) -> Dict[str, Any]:
    """Apply the plan and launch the hull and furnishing chain."""
    from app.core.building_assistant import apply
    data = await _building_body(location_id, request)
    if not isinstance(data.get("draft"), dict):
        raise HTTPException(status_code=400, detail="draft must be an object")
    result = await asyncio.to_thread(apply, location_id, data["draft"], data.get("hull"))
    return _building_result(result)


@router.get("/locations/{location_id}/building-assistant/status")
async def location_building_status(location_id: str) -> Dict[str, Any]:
    """Return process-local chain progress."""
    from app.core.building_assistant import status
    if not await asyncio.to_thread(get_location_by_id, location_id):
        raise HTTPException(status_code=404, detail="Location not found")
    return await asyncio.to_thread(status, location_id)


@router.post("/locations/{location_id}/building-assistant/undo")
async def location_building_undo(location_id: str, request: Request) -> Dict[str, Any]:
    """Restore the saved plan and previous model selection."""
    from app.core.building_assistant import undo
    data = await _building_body(location_id, request)
    if not isinstance(data.get("snapshot_id"), str) or not data["snapshot_id"].strip():
        raise HTTPException(status_code=400, detail="snapshot_id must be a non-empty string")
    return _building_result(await asyncio.to_thread(undo, location_id, data["snapshot_id"]))


async def _building_body(location_id: str, request: Request) -> dict:
    if not await asyncio.to_thread(get_location_by_id, location_id):
        raise HTTPException(status_code=404, detail="Location not found")
    try:
        data = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Body must be a JSON object")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object")
    return data


def _building_result(result: dict):
    if not result.get("ok"):
        from fastapi.responses import JSONResponse
        code = {"busy": 409, "not_found": 404}.get(result.get("error"), 400)
        return JSONResponse(status_code=code, content=result)
    return result


@router.post("/locations/{location_id}/hull/propose")
def location_hull_propose(location_id: str) -> Dict[str, Any]:
    """Suggest an editable style using one LLM call or validated defaults."""
    from app.core.hull_model import propose_hull
    result = propose_hull(location_id)
    _hull_check_result(result)
    return result


@router.post("/locations/{location_id}/hull/generate")
async def location_hull_generate(location_id: str, request: Request) -> Dict[str, Any]:
    """Validate and start a hull build with blocking work in the threadpool."""
    data = await request.json()
    return await asyncio.to_thread(_location_hull_generate_sync, location_id, data)


def _location_hull_generate_sync(location_id: str, data: Any) -> Dict[str, Any]:
    """Check geometry, style and Blender before claiming the background job."""
    from app.blender import runner
    from app.core import hull_model, hull_styles
    from app.core.hull_facts import hull_facts
    facts = hull_facts(None, location_id)
    _hull_check_result(facts)
    if not isinstance(data, dict) or not isinstance(data.get("description"), dict):
        raise HTTPException(status_code=400, detail="Body must contain a description object")
    raw = data["description"]
    styles = hull_styles.load_styles()
    style = raw.get("style")
    if style is not None and (not isinstance(style, str) or style not in styles):
        raise HTTPException(status_code=400, detail="unknown_style")
    description = hull_styles.validate_description(raw, styles)
    if not runner.is_available():
        raise HTTPException(status_code=503, detail="Blender is not available — the hull is built locally.")
    from app.core.hull_geometry import fit_budget
    try:
        style = styles[description["style"]]
        resolved = hull_model.resolved_materials(style)
        fit_budget(facts, style, description, resolved=resolved)
    except ValueError as error:
        if str(error) == "hull too large":
            raise HTTPException(status_code=400, detail="too_large") from error
        raise
    if not hull_model.trigger_hull_generation(location_id, description):
        raise HTTPException(status_code=409, detail="Hull generation is already running")
    return {"ok": True, "started": True, **_follow_hull_request(location_id, description)}


def _follow_hull_request(location_id: str, description: Dict[str, Any]) -> Dict[str, Any]:
    """A place World Dev asked a hull for keeps ONE request: the hull built last
    (its facade signs hang on that one, facade_signs.location_shell). Answers the revisions of the place
    and, when it was changed, the description it keeps now."""
    from app.core.world_ops import noting_revisions, update_location_with_extras
    with noting_revisions(location_id) as revisions:
        map3d = (get_location_by_id(location_id) or {}).get("map3d") or {}
        if map3d.get("hull_description") and map3d["hull_description"] != description:
            update_location_with_extras(location_id, {"map3d": {**map3d, "hull_description": description}})
            revisions["hull_description"] = description
    return revisions


@router.get("/door-styles")
def door_style_list() -> Dict[str, Any]:
    """List shipped door styles for authenticated readers."""
    from app.core.door_styles import load_door_styles
    return {"styles": [{"id": key, "name": style["name"],
                        "description": style["description"],
                        "thumbnail_url": f"/world/door-styles/{key}/thumbnail"}
                       for key, style in load_door_styles().items()]}


@router.get("/door-styles/{style_id}/thumbnail")
def door_style_thumbnail(style_id: str):
    """Build a door style thumbnail (Cycles) on demand."""
    from fastapi.responses import FileResponse
    from app.blender import runner
    from app.core.door_models import style_thumbnail
    from app.core.door_styles import load_door_styles
    if style_id not in load_door_styles():
        raise HTTPException(status_code=404, detail="Unknown door style")
    if not runner.is_available():
        raise HTTPException(status_code=503, detail="Blender is not available")
    try:
        path = style_thumbnail(style_id)
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail="Door preview build failed") from error
    return FileResponse(path, media_type="image/png")


@router.get("/window-styles")
def window_style_list() -> Dict[str, Any]:
    """List shipped window styles for authenticated readers."""
    from app.core.window_styles import load_window_styles
    return {"styles": [{"id": key, "name": style["name"],
                        "description": style["description"],
                        "thumbnail_url": f"/world/window-styles/{key}/thumbnail"}
                       for key, style in load_window_styles().items()]}


@router.get("/window-styles/{style_id}/thumbnail")
def window_style_thumbnail(style_id: str):
    """Build a window style thumbnail (Cycles) on demand."""
    from fastapi.responses import FileResponse
    from app.blender import runner
    from app.core.door_models import window_style_thumbnail as style_thumbnail
    from app.core.window_styles import load_window_styles
    if style_id not in load_window_styles():
        raise HTTPException(status_code=404, detail="Unknown window style")
    if not runner.is_available():
        raise HTTPException(status_code=503, detail="Blender is not available")
    try:
        path = style_thumbnail(style_id)
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail="Window preview build failed") from error
    return FileResponse(path, media_type="image/png")


@router.get("/hull-styles")
def hull_style_list() -> Dict[str, Any]:
    """List building styles with world overrides applied."""
    return {"styles": _hull_style_list()}


@router.put("/hull-styles/{style_id}")
async def hull_style_override(style_id: str, request: Request) -> Dict[str, Any]:
    """Store a validated style of this world: over a shipped one, or a new id."""
    from app.core import hull_styles
    if style_id not in hull_styles.load_styles() and not hull_styles.STYLE_ID.match(style_id):
        raise HTTPException(status_code=400, detail="A style id is 2–40 characters a-z, 0-9 and _")
    data = await request.json()
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    style = hull_styles.set_world_style(style_id, data)
    return {"id": style_id, **style, "origin": "world"}


@router.delete("/hull-styles/{style_id}")
def hull_style_reset(style_id: str) -> Dict[str, Any]:
    """Remove a world override, revealing the shared style again."""
    from app.core.hull_styles import delete_world_style
    return {"ok": delete_world_style(style_id)}


@router.delete("/locations/{location_id}/model3d")
def location_model3d_delete(location_id: str, file: str = "") -> Dict[str, Any]:
    """Remove ONE stored building model (?file=<name>) or all of them (no
    param). Deleting the active one re-points the selection."""
    from app.core.location_model3d import delete_building_model
    if not get_location_by_id(location_id):
        raise HTTPException(status_code=404, detail="Location not found")
    return {"status": "success",
            "removed": delete_building_model(location_id, filename=file)}


@router.post("/locations/{location_id}/model3d/select")
async def location_model3d_select(location_id: str, request: Request) -> Dict[str, Any]:
    """Make a stored model the ACTIVE building model of a resolution tier
    (body: {file, tier?}) — the one the clients get via
    /play/locations/{id}/model?tier=. An empty {file} deselects: on the
    default tier nothing is rendered until another one is chosen/generated,
    on any other tier that tier ceases to exist."""
    data = await request.json()
    return await asyncio.to_thread(_location_model3d_select_sync, location_id,
                                   data)


def _location_model3d_select_sync(location_id: str,
                                  data: Any) -> Dict[str, Any]:
    """The blocking body of ``location_model3d_select`` — runs in the
    threadpool."""
    from app.core.location_model3d import select_model
    if not get_location_by_id(location_id):
        raise HTTPException(status_code=404, detail="Location not found")
    filename = str((data or {}).get("file") or "").strip()
    tier = _tier((data or {}).get("tier"))
    if not select_model(location_id, filename, tier=tier):
        raise HTTPException(status_code=404, detail="Model not found")
    return {"status": "success", "active": filename, "tier": tier}


@router.get("/locations/{location_id}/model3d/files/{filename}")
def location_model3d_file(location_id: str, filename: str, request: Request):
    """Serve ONE stored building model by filename — the admin viewer previews
    non-active models with it (clients only ever see the active one)."""
    from app.core.location_model3d import model_file_path
    from app.core.http_files import etag_file_response, glb_file_response
    p = model_file_path(location_id, filename)
    if not p:
        raise HTTPException(status_code=404, detail="Model not found")
    if p.suffix.lower() == ".glb":
        return glb_file_response(p, request)
    return etag_file_response(p, request, "application/octet-stream")


@router.post("/locations/{location_id}/model3d/rotation")
async def location_model3d_rotation(location_id: str, request: Request) -> Dict[str, Any]:
    """Persist a building model's orientation fix (body: {x,y,z} in degrees,
    snapped to 90-degree steps; optional {file} targets a stored model, default
    the active one). Delivered to every client via /model/meta — generated
    meshes come out arbitrarily oriented, the admin dials the fix in the
    viewer."""
    data = await request.json()
    return await asyncio.to_thread(_location_model3d_rotation_sync,
                                   location_id, data)


def _location_model3d_rotation_sync(location_id: str,
                                    data: Any) -> Dict[str, Any]:
    """The blocking body of ``location_model3d_rotation`` — runs in the
    threadpool."""
    from app.core.location_model3d import set_rotation
    if not get_location_by_id(location_id):
        raise HTTPException(status_code=404, detail="Location not found")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        meta = set_rotation(location_id, data,
                            filename=str(data.get("file") or "").strip())
    except ValueError:
        raise HTTPException(status_code=404, detail="No model")
    return {"meta": meta}


@router.post("/locations/{location_id}/model3d/offset")
async def location_model3d_offset(location_id: str, request: Request) -> Dict[str, Any]:
    """Persist a building model's vertical placement offset (body:
    {offset_y}/{offset_x}/{offset_z}/{walk_y} in metres, ±, each optional; {file} targets a stored model, default
    the active one). Delivered via /model/meta — a model property (socket
    thickness varies); negative sinks the model into the terrain. ``walk_y``
    is the walkable surface above the model bottom (stand height of overlay
    zones on an area location)."""
    data = await request.json()
    return await asyncio.to_thread(_location_model3d_offset_sync, location_id,
                                   data)


def _location_model3d_offset_sync(location_id: str,
                                  data: Any) -> Dict[str, Any]:
    """The blocking body of ``location_model3d_offset`` — runs in the
    threadpool."""
    from app.core.location_model3d import set_offset_y
    if not get_location_by_id(location_id):
        raise HTTPException(status_code=404, detail="Location not found")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        meta = set_offset_y(location_id, data.get("offset_y"),
                            offset_x=data.get("offset_x"),
                            offset_z=data.get("offset_z"),
                            walk_y=data.get("walk_y"),
                            filename=str(data.get("file") or "").strip())
    except ValueError:
        raise HTTPException(status_code=404, detail="No model")
    return {"meta": meta}


@router.post("/locations/{location_id}/model3d/width")
async def location_model3d_width(location_id: str, request: Request) -> Dict[str, Any]:
    """Persist a building model's real-world width in metres (body:
    {width_m}, 0/empty = undeclared; optional {file}). THE scale dial since
    contract v6 Nr. 3: the model's largest side — measured after the yaw —
    becomes this many metres. Undeclared, the location's own width
    (map3d.plan_width_m) stands in, which is exactly what the retired
    map3d.size produced at its default 1."""
    data = await request.json()
    return await asyncio.to_thread(_location_model3d_width_sync, location_id,
                                   data)


def _location_model3d_width_sync(location_id: str,
                                 data: Any) -> Dict[str, Any]:
    """The blocking body of ``location_model3d_width`` — runs in the
    threadpool."""
    from app.core.location_model3d import set_width_m
    if not get_location_by_id(location_id):
        raise HTTPException(status_code=404, detail="Location not found")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        meta = set_width_m(location_id, data.get("width_m"),
                           filename=str(data.get("file") or "").strip())
    except ValueError:
        raise HTTPException(status_code=404, detail="No model")
    return {"meta": meta}


# The former /model3d/floors and /model3d/height endpoints are gone
# (2026-07-28): both existed to squash a building model in Y. A model is
# scaled by ONE factor on all three axes now, and since v6 Nr. 3 that factor
# comes from its DECLARED REAL WIDTH (/model3d/width above); the storey
# height is a location dial in real metres (map3d.storey_height_m).


# --- Room models (AV3D-2) — same store/contract as the building model, one
# per room (stem room_<room_id>, shared with clones via the template rooms).

def _require_room(location_id: str, room_id: str) -> None:
    loc = get_location_by_id(location_id)
    if not loc:
        raise HTTPException(status_code=404, detail="Location not found")
    from app.models.world import get_room_by_id
    if not get_room_by_id(loc, room_id):
        raise HTTPException(status_code=404, detail="Room not found")


@router.get("/locations/{location_id}/rooms/{room_id}/model3d/status")
def room_model3d_status(location_id: str, room_id: str) -> Dict[str, Any]:
    """Room-model status: {exists, pending, meta, backends, default,
    shrink_backends} — same shape as the building twin, plus
    ``meta.surface_status``: the STATE of the walkable surface baked out of
    the active model ({state, cols, rows, step}). Named apart from the
    ``surface`` of the scene recipe on purpose — that one is the lattice
    itself, and two fields of one name carrying different things is how a
    consumer ends up sampling a status dict (Minor 9)."""
    from app.core.location_model3d import find_building_model, get_building_info
    from app.core.model_surface import surface_status
    _require_room(location_id, room_id)
    info = get_building_info(location_id, room_id=room_id)
    meta = info.get("meta")
    if isinstance(meta, dict):
        # Judged against the CURRENT orientation fix — a surface baked before
        # the admin turned the model reads as stale, not as baked.
        meta["surface_status"] = surface_status(
            find_building_model(location_id, room_id), meta.get("rotation"))
    return info


@router.post("/locations/{location_id}/rooms/{room_id}/model3d/generate")
async def room_model3d_generate(location_id: str, room_id: str,
                                request: Request) -> Dict[str, Any]:
    """Generate the room's 3D model from a gallery image assigned to the room
    (body: {source_image, backend?, face_num?, texture_size?, tier?,
    lod_faces?, view_images?: {back?, left?, right?}}). Same tier and
    view-image contract as the building model. Background job —
    poll status."""
    data = await request.json()
    return await asyncio.to_thread(_room_model3d_generate_sync, location_id,
                                   room_id, data)


def _room_model3d_generate_sync(location_id: str, room_id: str,
                                data: Any) -> Dict[str, Any]:
    """The blocking body of ``room_model3d_generate`` — runs in the
    threadpool."""
    from app.core.location_model3d import trigger_generation
    _require_room(location_id, room_id)
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    source_image = str(data.get("source_image") or "").strip()
    if not source_image:
        raise HTTPException(status_code=400,
                            detail="source_image required (a gallery image assigned to the room)")
    backend = str(data.get("backend") or "").strip()
    if backend:
        require_explicit_backend(backend, media="mesh")
    if not trigger_generation(location_id, source_image=source_image,
                              backend_glob=backend, room_id=room_id,
                              face_num=_mesh_int(data.get("face_num")) or None,
                              texture_size=_mesh_int(data.get("texture_size")) or None,
                              tier=_tier(data.get("tier")),
                              lod_faces=_mesh_int(data.get("lod_faces")) or None,
                              view_images=_view_images_body(location_id, data) or None):
        if data.get("once"):
            raise HTTPException(status_code=409, detail=BEING_MADE)
        return {"status": "already_running"}
    return {"status": "generating"}


@router.post("/locations/{location_id}/rooms/{room_id}/model3d/shrink")
async def room_model3d_shrink(location_id: str, room_id: str,
                              request: Request) -> Dict[str, Any]:
    """Reduce a STORED room model to a low variant (body: {file, backend?,
    face_num?, texture_size?}). Same contract as the building twin —
    including the 400 on a source mesh that cannot be reduced."""
    from app.core.location_model3d import model_file_path, trigger_shrink
    _require_room(location_id, room_id)
    body = _shrink_body(await request.json())
    if not model_file_path(location_id, body["source_file"], room_id):
        raise HTTPException(status_code=404, detail="Model not found")
    return _shrink_start(trigger_shrink, location_id, room_id=room_id, **body)


@router.post("/locations/{location_id}/rooms/{room_id}/model3d/lod")
def room_model3d_lod(location_id: str, room_id: str,
                     ratio: float = 0) -> Dict[str, Any]:
    """Build the room diorama's distance mesh on the CPU (Blender Decimate) —
    same contract as the building twin, with the room's own default ratio (a
    diorama is mostly flat walls and tolerates far less reduction than a
    compact prop)."""
    from app.core.location_model3d import build_low_tier
    _require_room(location_id, room_id)
    return _lod_result(build_low_tier, location_id, room_id, ratio=ratio,
                       kind="room")


@router.post("/locations/{location_id}/rooms/{room_id}/model3d/upload")
async def room_model3d_upload(location_id: str, room_id: str,
                              request: Request) -> Dict[str, Any]:
    """Upload a GLB as the room's 3D model (validated as an unrigged GLB with
    an embedded texture; force=1 stores despite validation errors)."""
    from app.core.location_model3d import save_uploaded_building
    from app.core.model_validate import validate_static_glb
    _require_room(location_id, room_id)
    guard_content_length(request, max_bytes=MODEL_UPLOAD_MAX_BYTES,
                         what="Room model")
    form = await request.form()
    file = form.get("file")
    if not file:
        raise HTTPException(status_code=400, detail="No file uploaded")
    if not (file.filename or "").lower().endswith(".glb"):
        raise HTTPException(status_code=400,
                            detail="Room models must be a GLB (embedded texture, no rig)")
    contents = await read_upload_capped(file, max_bytes=MODEL_UPLOAD_MAX_BYTES,
                                        what="Room model")
    result = validate_static_glb(contents)
    force = str(form.get("force") or "").strip().lower() in ("1", "true", "yes")
    if not result["ok"] and not force:
        raise HTTPException(status_code=422, detail={
            "reason": "invalid_model",
            "errors": result["errors"],
            "warnings": result["warnings"],
        })
    meta = save_uploaded_building(location_id, contents,
                                  source_image=str(form.get("source_image") or ""),
                                  room_id=room_id, tier=_tier(form.get("tier")))
    return {"status": "success", **meta, "warnings": result["warnings"]}


@router.delete("/locations/{location_id}/rooms/{room_id}/model3d")
def room_model3d_delete(location_id: str, room_id: str, file: str = "") -> Dict[str, Any]:
    """Remove ONE stored room model (?file=<name>) or all of them (no param)."""
    from app.core.location_model3d import delete_building_model
    _require_room(location_id, room_id)
    return {"status": "success",
            "removed": delete_building_model(location_id, room_id=room_id,
                                             filename=file)}


@router.post("/locations/{location_id}/rooms/{room_id}/model3d/select")
async def room_model3d_select(location_id: str, room_id: str,
                              request: Request) -> Dict[str, Any]:
    """Make a stored model the ACTIVE room model of a resolution tier (body:
    {file, tier?}). An empty {file} on the default tier selects NO model — the
    room renders without a diorama."""
    data = await request.json()
    return await asyncio.to_thread(_room_model3d_select_sync, location_id,
                                   room_id, data)


def _room_model3d_select_sync(location_id: str, room_id: str,
                              data: Any) -> Dict[str, Any]:
    """The blocking body of ``room_model3d_select`` — runs in the
    threadpool."""
    from app.core.location_model3d import select_model
    _require_room(location_id, room_id)
    filename = str((data or {}).get("file") or "").strip()
    tier = _tier((data or {}).get("tier"))
    if not select_model(location_id, filename, room_id=room_id, tier=tier):
        raise HTTPException(status_code=404, detail="Model not found")
    return {"status": "success", "active": filename, "tier": tier}


@router.get("/locations/{location_id}/rooms/{room_id}/model3d/files/{filename}")
def room_model3d_file(location_id: str, room_id: str, filename: str, request: Request):
    """Serve ONE stored room model by filename (admin preview)."""
    from app.core.location_model3d import model_file_path
    from app.core.http_files import etag_file_response, glb_file_response
    p = model_file_path(location_id, filename, room_id=room_id)
    if not p:
        raise HTTPException(status_code=404, detail="Model not found")
    if p.suffix.lower() == ".glb":
        return glb_file_response(p, request)
    return etag_file_response(p, request, "application/octet-stream")


@router.post("/locations/{location_id}/rooms/{room_id}/model3d/rotation")
async def room_model3d_rotation(location_id: str, room_id: str,
                                request: Request,
                                _: Dict[str, Any] = Depends(require_admin),
                                ) -> Dict[str, Any]:
    """Persist a room model's orientation fix ({x,y,z} in 90-degree steps;
    optional {file} targets a stored model, default the active one) — same
    contract as the building model."""
    data = await request.json()
    return await asyncio.to_thread(_room_model3d_rotation_sync, location_id,
                                   room_id, data)


def _room_model3d_rotation_sync(location_id: str, room_id: str,
                                data: Any) -> Dict[str, Any]:
    """The blocking body of ``room_model3d_rotation`` — runs in the
    threadpool."""
    from app.core.location_model3d import set_rotation
    _require_room(location_id, room_id)
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        meta = set_rotation(location_id, data, room_id=room_id,
                            filename=str(data.get("file") or "").strip())
    except ValueError:
        raise HTTPException(status_code=404, detail="No model")
    return {"meta": meta}


@router.post("/locations/{location_id}/rooms/{room_id}/model3d/walk_y")
async def room_model3d_walk_y(location_id: str, room_id: str,
                              request: Request,
                              _: Dict[str, Any] = Depends(require_admin),
                              ) -> Dict[str, Any]:
    """Persist a room model's WALKABLE floor height (body: {walk_y} in world
    metres above the diorama's final lower edge, 0..5; empty/null removes it;
    optional {file}). Diorama floors are modelled — podiums, sunken lounges
    or holes make the standing height unmeasurable from outside, so the admin
    dials it against the reference figure. Delivered via /model/meta and as
    ``walk_y_world`` on the room's spec in /play/locations/{id}/scene."""
    data = await request.json()
    return await asyncio.to_thread(_room_model3d_walk_y_sync, location_id,
                                   room_id, data)


def _room_model3d_walk_y_sync(location_id: str, room_id: str,
                              data: Any) -> Dict[str, Any]:
    """The blocking body of ``room_model3d_walk_y`` — runs in the
    threadpool."""
    from app.core.location_model3d import set_walk_y
    _require_room(location_id, room_id)
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        meta = set_walk_y(location_id, room_id, data.get("walk_y"),
                          filename=str(data.get("file") or "").strip())
    except ValueError:
        raise HTTPException(status_code=404, detail="No model")
    return {"meta": meta}


@router.post("/locations/{location_id}/rooms/{room_id}/model3d/surface")
def room_model3d_surface(location_id: str, room_id: str,
                         _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Bake (or re-bake) the room model's walkable surface in the background.
    ``force``: the admin asked for it, so a surface that is already valid is
    baked again rather than skipped. Answers immediately — the bake waits for
    its own Blender slot, so there is no busy state to report."""
    from app.core.location_model3d import request_surface
    _require_room(location_id, room_id)
    request_surface(location_id, room_id, force=True)
    return {"queued": True}


@router.post("/locations/{location_id}/rooms/{room_id}/model3d/width")
async def room_model3d_width(location_id: str, room_id: str,
                             request: Request,
                             _: Dict[str, Any] = Depends(require_admin),
                             ) -> Dict[str, Any]:
    """Persist a room model's real-world width in metres (body: {width_m},
    0/empty = undeclared; optional {file}). The admin estimates the
    largest side from the source image; placement stays untouched — the
    value makes the room's content scale explicit (rect extent / width_m)
    and figures in the room derive from it (1.7 m × scale)."""
    data = await request.json()
    return await asyncio.to_thread(_room_model3d_width_sync, location_id,
                                   room_id, data)


def _room_model3d_width_sync(location_id: str, room_id: str,
                             data: Any) -> Dict[str, Any]:
    """The blocking body of ``room_model3d_width`` — runs in the threadpool."""
    from app.core.location_model3d import request_surface, set_width_m
    _require_room(location_id, room_id)
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        meta = set_width_m(location_id, data.get("width_m"), room_id=room_id,
                           filename=str(data.get("file") or "").strip())
    except ValueError:
        raise HTTPException(status_code=404, detail="No model")
    # THE WIDTH IS THE LATTICE RESOLUTION. The surface step is 0.25 WORLD
    # metres, cast in model units at the scale this very number decides — a
    # calibration from 1 m to 12 m leaves a lattice twelve times too coarse
    # behind, and it would stay that way (the stored one is still valid for
    # its file and fix, so nothing re-bakes it). Hence force, in the
    # background; the in-flight guard bounds a rapid series of edits to one
    # extra run.
    request_surface(location_id, room_id, force=True)
    return {"meta": meta}


# ── Surface textures (AV3D-13) ──
# Global tileable ground materials for terrain tiles; the 3D client reads
# them via GET /assets/surface-textures. ONE texture per kind (open
# vocabulary matching `terrain`); managed from the Map tab.

@router.get("/surface-textures")
def surface_textures_admin() -> Dict[str, Any]:
    """Admin listing: textures + running generations + backends with their
    resolved use-case style, so the dialog can show and edit the COMPLETE
    final prompt before generating (final-prompt rule).

    ``world_seasons`` / ``current_season`` are the world's season names and
    the one it is in now (E2c): a version can be selected FOR a season, and
    the picker offers exactly those names. An empty list = a world without
    seasons, and then the season controls stay away."""
    from app.core.surface_textures import (admin_list, compose_prompt,
                                            is_pending, maps_pending)
    from app.imagegen.service import get_image_service
    svc = get_image_service()
    backends = []
    try:
        for b in svc.list_available_backends(media="image"):
            style = compose_prompt("", b)
            # False = no negative input (auto/yes/no resolved in
            # negation_fold): the form hides the field, and the handoff folds
            # whatever negative is submitted into the prompt as negations.
            backends.append({"name": b.name,
                             "prompt_style": style["style"],
                             "prompt_negative": style["negative"],
                             "supports_negative_prompt": bool(
                                 getattr(b, "supports_negative_prompt", True))})
    except Exception:
        pass
    from app.core.surface_textures import get_blends
    # No `subjects` map any more: the description is a plain field on the
    # kind (admin_list), and it is the only text that reaches a prompt. The
    # curated wording is seeded INTO that field when a kind is created, so
    # there is nothing left for the dialog to merge.
    from app.core.game_time import get_calendar
    from app.core.timeutils import game_time
    cal = get_calendar()
    try:
        current = (cal.seasons[game_time().parts(cal).season_index].name
                   if cal.seasons else "")
    except Exception:
        current = ""
    return {"textures": admin_list(), "pending": is_pending(),
            "maps_pending": maps_pending(),
            "backends": backends, "blends": get_blends(),
            "world_seasons": [s.name for s in cal.seasons],
            "current_season": current}


@router.post("/surface-textures/generate")
async def surface_texture_generate(request: Request) -> Dict[str, Any]:
    """Generate ONE kind's texture via the image pipeline (body: {name?,
    kind?, description?, backend?, prompt?, negative?} — prompt/negative come
    verbatim from the dialog, empty = server-composed use-case default).

    A NEW kind needs only a name: the server derives the id from it and
    answers with the id it used. Sending an explicit ``kind`` overrides that
    — the caller never has to slugify anything itself."""
    data = await request.json()
    return await asyncio.to_thread(_surface_texture_generate_sync, data)


def _surface_texture_generate_sync(data: Any) -> Dict[str, Any]:
    """The blocking body of ``surface_texture_generate`` — runs in the
    threadpool."""
    from app.core.surface_textures import SurfaceLibraryCorrupt, trigger_generation
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        kind = trigger_generation(
            str(data.get("kind") or ""),
            name=str(data.get("name") or ""),
            description=str(data.get("description") or ""),
            backend_glob=str(data.get("backend") or "").strip(),
            prompt=str(data.get("prompt") or ""),
            negative=str(data.get("negative") or ""))
    except SurfaceLibraryCorrupt as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not kind:
        raise HTTPException(
            status_code=400,
            detail="a name (or an id) is required — the id is derived from the name")
    if kind == "busy":
        return {"status": "already_running"}
    return {"status": "generating", "kind": kind}


@router.post("/surface-textures/{kind}/meta")
async def surface_texture_meta(kind: str, request: Request) -> Dict[str, Any]:
    """Name (free text, spaces welcome), description, material class and PBR
    mode of a kind (body: {name?, description?, material?, pbr?}; '' clears a
    field, a matte material or relief PBR mode clears the declaration). The id
    is NOT editable — it sits in file names and in world data (terrain,
    level_floors, room floor kinds, blend toward), so changing it would be a
    data migration."""
    data = await request.json()
    return await asyncio.to_thread(_surface_texture_meta_sync, kind, data)


def _surface_texture_meta_sync(kind: str, data: Any) -> Dict[str, Any]:
    """The blocking body of ``surface_texture_meta`` — runs in the
    threadpool."""
    from app.core.surface_textures import SurfaceLibraryCorrupt, set_kind_meta
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        entry = set_kind_meta(kind, name=data.get("name"),
                              description=data.get("description"),
                              material=data.get("material"),
                              pbr=data.get("pbr"))
    except SurfaceLibraryCorrupt as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if entry is None:
        raise HTTPException(status_code=400, detail="invalid kind")
    return {"status": "ok", "meta": entry}


@router.post("/surface-textures/blends/{kind}")
async def surface_texture_blend_set(kind: str, request: Request) -> Dict[str, Any]:
    """Create/replace a COMPOSITION entry (AV3D-13 v2, body: {blend}) —
    a zone gradient toward a neighbor kind instead of a texture; the
    client mixes it generically. A blend wins over texture files of the
    same kind in the client list."""
    data = await request.json()
    return await asyncio.to_thread(_surface_texture_blend_set_sync, kind, data)


def _surface_texture_blend_set_sync(kind: str, data: Any) -> Dict[str, Any]:
    """The blocking body of ``surface_texture_blend_set`` — runs in the
    threadpool."""
    from app.core.surface_textures import SurfaceLibraryCorrupt, set_blend
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        clean = set_blend(kind, data.get("blend"))
    except SurfaceLibraryCorrupt as e:
        raise HTTPException(status_code=409, detail=str(e))
    if clean is None:
        raise HTTPException(status_code=400,
                            detail="bad kind or blend (toward + ordered zones required)")
    return {"status": "ok", "blend": clean}


@router.delete("/surface-textures/blends/{kind}")
def surface_texture_blend_delete(kind: str) -> Dict[str, Any]:
    from app.core.surface_textures import SurfaceLibraryCorrupt, delete_blend
    try:
        deleted = delete_blend(kind)
    except SurfaceLibraryCorrupt as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not deleted:
        raise HTTPException(status_code=404, detail="No blend for this kind")
    return {"status": "deleted"}


@router.post("/surface-textures/{kind}/upload")
async def surface_texture_upload(kind: str, file: UploadFile = File(...),
                                 name: str = Form("")) -> Dict[str, Any]:
    """Upload a texture for a kind (JPEG/PNG/WebP, sniffed; ≤ 10 MB). Like a
    generation this may CREATE the kind: pass ``kind`` as ``-`` and a ``name``
    form field, and the server derives the id and answers with it."""
    from app.core.surface_textures import SurfaceLibraryCorrupt, save_uploaded
    contents = await read_upload_capped(file, what="Texture")
    ensure_image(contents, filename=(file.filename or ""), what="Texture")
    try:
        res = save_uploaded("" if kind == "-" else kind, contents, name=name)
    except SurfaceLibraryCorrupt as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error") or "upload failed")
    return res


@router.post("/surface-textures/{kind}/size")
async def surface_texture_size(kind: str, request: Request) -> Dict[str, Any]:
    """Set the physical edge length in metres (body: {size_m}, optional
    {file} targets a stored version, default the active one; 3 = default)."""
    data = await request.json()
    return await asyncio.to_thread(_surface_texture_size_sync, kind, data)


def _surface_texture_size_sync(kind: str, data: Any) -> Dict[str, Any]:
    """The blocking body of ``surface_texture_size`` — runs in the
    threadpool."""
    from app.core.surface_textures import set_size_m
    if not isinstance(data, dict) or not set_size_m(
            kind, data.get("size_m"), filename=str(data.get("file") or "").strip()):
        raise HTTPException(status_code=400, detail="bad kind or size_m")
    return {"status": "ok"}


@router.post("/surface-textures/{kind}/select")
async def surface_texture_select(kind: str, request: Request) -> Dict[str, Any]:
    """Make a stored version the ACTIVE one (body: {file, season?}) — the one
    the 3D client gets via /assets/surface-textures.

    ``season`` targets one SEASON SLOT of the kind instead of its seasonless
    default (E2c): the world shows that version while that season lasts and
    falls back to the default otherwise. An empty ``file`` WITH a season clears
    that slot again. The answer carries the kind's slots as they now stand, so
    the strip re-draws from the server rather than from a guess."""
    data = await request.json()
    return await asyncio.to_thread(_surface_texture_select_sync, kind, data)


def _surface_texture_select_sync(kind: str, data: Any) -> Dict[str, Any]:
    """The blocking body of ``surface_texture_select`` — runs in the
    threadpool."""
    from app.core.surface_textures import SurfaceLibraryCorrupt, select_texture, selection_slots
    try:
        if not isinstance(data, dict) or not select_texture(
                kind, str(data.get("file") or "").strip(),
                season=str(data.get("season") or "").strip()):
            raise HTTPException(status_code=404, detail="No such texture version")
    except SurfaceLibraryCorrupt as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"status": "ok", "slots": selection_slots(kind)}


@router.delete("/surface-textures/{kind}")
def surface_texture_delete(kind: str, file: str = "") -> Dict[str, Any]:
    """Remove ONE version (?file=) or ALL versions of the kind. Deleting
    the active version moves the selection to the newest remaining one."""
    from app.core.surface_textures import SurfaceLibraryCorrupt, delete_texture
    try:
        deleted = delete_texture(kind, filename=file.strip())
    except SurfaceLibraryCorrupt as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not deleted:
        raise HTTPException(status_code=404, detail="No texture for this kind")
    return {"status": "deleted"}


@router.post("/surface-textures/{kind}/maps")
async def surface_texture_maps(kind: str, request: Request) -> Dict[str, Any]:
    """Trigger PBR map estimation for ONE stored version of a kind (body:
    {filename?, backend?}; empty filename = the kind's active/base file)."""
    import json
    raw = await request.body()
    if not raw or not raw.strip():
        data: Any = {}
    else:
        try:
            data = json.loads(raw)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid JSON body")
    return await asyncio.to_thread(_surface_texture_maps_sync, kind, data)


def _surface_texture_maps_sync(kind: str, data: Any) -> Dict[str, Any]:
    """The blocking body of ``surface_texture_maps`` — runs in the
    threadpool."""
    from app.core.surface_textures import trigger_maps
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    res = trigger_maps(
        kind,
        filename=str(data.get("filename") or "").strip(),
        backend_glob=str(data.get("backend") or "").strip(),
    )
    if not res:
        raise HTTPException(status_code=400, detail="invalid kind or texture version")
    if res == "busy":
        raise HTTPException(status_code=409, detail="PBR map generation already running")
    return {"ok": True, "kind": res}


# ── Props (plan-room-props.md) ──
# Prop library CRUD (single furnishing objects). Read-serving is /assets/props;
# the 3D map client reads the library from there. Placement into a room (the
# room recipe) is Fable's part and lives elsewhere.


@router.get("/props")
def props_admin() -> Dict[str, Any]:
    """Admin listing: all props (full sidecar detail) + running generations +
    the available backends. ``image_backends`` carry their resolved ``prop``
    use-case style so the dialog can show and edit the COMPLETE final source
    prompt (final-prompt rule); ``mesh_backends`` are the rig-'none' img2mesh
    aliases and ``mesh_default`` the admin's configured one among them ('' =
    none) — the tab shows THAT backend's face count as the placeholder behind
    a variant's face budget, i.e. the number a run would really start on.
    ``prompt_styles``/``prompt_negatives`` carry the same three prop use cases
    (front, back, side) so the view dialog can prefill both fields per view."""
    from app.core.props import (compose_prompt, is_pending, list_props,
                                pending_variants)
    from app.core.model3d import list_mesh_backends
    from app.imagegen.service import get_image_service
    svc = get_image_service()
    mesh = list_mesh_backends(occasion="mesh_object")
    image_backends = []
    try:
        for b in svc.list_available_backends(media="image"):
            # The three prop use cases the image dialog may render into (front
            # keeps "prop", the extra views their own siblings) — RAW styles
            # with the {subject} slot, the dialog weaves per view. Each use
            # case composes ONCE; style and negative come out of that one run,
            # and the flat front fields are that same "prop" result.
            composed = {uc: compose_prompt("", b, use_case=uc)
                        for uc in ("prop", "prop_back", "prop_side")}
            style = composed["prop"]
            styles = {uc: c["style"] for uc, c in composed.items()}
            negatives = {uc: c["negative"] for uc, c in composed.items()}
            # False = no negative input (auto/yes/no resolved in
            # negation_fold): the form hides the field, and the handoff folds
            # whatever negative is submitted into the prompt as negations.
            image_backends.append({"name": b.name,
                                   "prompt_style": style["style"],
                                   "prompt_styles": styles,
                                   "prompt_negative": style["negative"],
                                   "prompt_negatives": negatives,
                                   # Reference slots: the view dialog offers
                                   # "front as reference" only where one exists.
                                   "ref_slot_count": int(
                                       getattr(b, "ref_slot_count", 0) or 0),
                                   "supports_negative_prompt": bool(
                                       getattr(b, "supports_negative_prompt",
                                               True))})
    except Exception:
        pass
    # A backdrop building's model is edited on the map (/world/buildings), never picked as a prop.
    return {"props": [p for p in list_props(full=True) if not p.get("building")], "pending": is_pending(),
            # WHICH variant of a pending prop is running, by store index — the
            # strip puts its spinner on that chip, while `pending` stays the
            # aggregate the library row shows.
            "generating_variants": pending_variants(),
            "image_backends": image_backends,
            "mesh_backends": mesh.get("backends", []),
            "mesh_default": mesh.get("default", "")}


async def _require_prop_picks(data: Dict[str, Any]) -> None:
    """Answer a dead explicit pick of a prop chain request with 503 before
    the background chain starts: the image pick unless the run only meshes,
    the mesh pick unless it only renders the image."""
    image_pick = str(data.get("image_backend") or "").strip()
    mesh_pick = str(data.get("mesh_backend") or "").strip()
    if image_pick and not data.get("mesh_only"):
        await require_explicit_backend_async(image_pick)
    if mesh_pick and not data.get("image_only"):
        await require_explicit_backend_async(mesh_pick, media="mesh")


def _start_prop_generation(prop_id: str, data: Dict[str, Any], **kwargs: Any) -> bool:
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


@router.post("/props/generate")
async def prop_generate(request: Request) -> Dict[str, Any]:
    """Create a prop from a prompt and kick off the source→mesh chain (body:
    {name, category?, width_m?, depth_m?, height_m?, prompt?, negative?,
    image_backend?, mesh_backend?, key_areas?}). Missing dims become the
    largest given one; they are refined from the mesh proportions once the
    model exists. Size and description land on the prop's FIRST MODEL VARIANT,
    where both live (2026-08-25); every further variant gets its own in the
    variant strip. ``key_areas`` (``["picture", "glass"]``) asks the render
    for chroma-key panels and has every landing mesh split into picture areas
    (spec-picture-props.md § 2/3); an unknown kind is a 400.
    Background job — poll /world/props for pending."""
    data = await request.json()
    return await asyncio.to_thread(_prop_generate_sync, data)


def _prop_generate_sync(data: Any) -> Dict[str, Any]:
    """The blocking body of ``prop_generate`` — runs in the threadpool."""
    from app.core.props import create_prop, trigger_generation
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    name = str(data.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name required")
    # Explicit picks are answered before the prop record exists — a dead
    # pick would otherwise leave a prop behind whose chain failed in the
    # background.
    image_pick = str(data.get("image_backend") or "").strip()
    mesh_pick = str(data.get("mesh_backend") or "").strip()
    if image_pick:
        require_explicit_backend(image_pick)
    if mesh_pick:
        require_explicit_backend(mesh_pick, media="mesh")
    try:
        prop = create_prop(name=name, category=str(data.get("category") or ""),
                           width_m=data.get("width_m"), depth_m=data.get("depth_m"),
                           height_m=data.get("height_m"),
                           description=str(data.get("description") or ""),
                           prompt=str(data.get("prompt") or ""),
                           source="generated", key_areas=data.get("key_areas"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    trigger_generation(prop["id"],
                        prompt=str(data.get("prompt") or ""),
                        negative=str(data.get("negative") or ""),
                        image_backend_glob=image_pick,
                        mesh_backend_glob=mesh_pick,
                        face_num=_mesh_int(data.get("face_num")) or None,
                        texture_size=_mesh_int(data.get("texture_size")) or None,
                        tier=_tier(data.get("tier")),
                        lod_faces=_mesh_lod(data))
    return {"status": "generating", "prop": prop}


@router.post("/props")
async def prop_create(request: Request) -> Dict[str, Any]:
    """Create a prop record (body: {name, category?, width_m?, depth_m?,
    height_m?, description?, tags?, key_areas?, mount?}). Missing dims become
    the largest given one; size and description land on the prop's FIRST MODEL
    VARIANT, where both live (2026-08-25). The model/source files follow via
    upload or the generation chain. ``key_areas`` (``["picture", "glass"]``)
    has every landing mesh split into picture areas; an unknown kind is a 400.
    ``mount`` (floor / wall / ceiling / surface) says which surface the piece
    is set down on — omitted means unclassified, an unknown kind is a 400."""
    data = await request.json()
    return await asyncio.to_thread(_prop_create_sync, data)


def _prop_create_sync(data: Any) -> Dict[str, Any]:
    """The blocking body of ``prop_create`` — runs in the threadpool."""
    from app.core.props import create_prop
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    name = str(data.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name required")
    try:
        prop = create_prop(name=name, category=str(data.get("category") or ""),
                           width_m=data.get("width_m"), depth_m=data.get("depth_m"),
                           height_m=data.get("height_m"), tags=data.get("tags"),
                           description=str(data.get("description") or ""),
                           key_areas=data.get("key_areas"),
                           mount=str(data.get("mount") or ""))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "ok", "prop": prop}


# ── Prop Import / Export ──
# Registered BEFORE the /props/{prop_id} routes: "import" is a literal path
# and would otherwise be swallowed by the id placeholder.

@router.post("/props/import")
async def import_prop_route(
    file: UploadFile = File(...),
    overwrite: bool = Form(False),
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Import a prop ZIP. The prop id is kept; an existing id answers
    ``{"status": "exists"}`` unless `overwrite` is set."""
    from app.core.content_io import import_prop_from_zip
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Only ZIP files are allowed")
    content = await read_upload_capped(file, max_bytes=max_pack_bytes(),
                                       what="Prop ZIP")
    try:
        return import_prop_from_zip(content, overwrite=overwrite)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/props/mount-classify")
async def prop_mount_classify(
    request: Request,
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Have the LLM classify HOW props are mounted (body: ``{prop_ids?: [...]}``)
    → ``{classified, mounts: {prop_id: mount}, unresolved: [prop_id, …]}``.

    Without ``prop_ids`` every prop that has no ``mount`` yet is classified;
    with them exactly those, whatever they say today. Each answer is stored
    as a SUGGESTION (``mount_suggested``) the admin confirms or corrects in
    the prop detail. Nothing to classify is a 409 — the button would otherwise
    report a successful run over an LLM call that never happened.

    The props go out in batches, and a batch that fails costs only ITS props
    (they come back in ``unresolved``); only a run in which NOT ONE batch got
    through is an error, and that one is a 502 naming the upstream failure.
    """
    data = await request.json() if await request.body() else {}
    return await asyncio.to_thread(_prop_mount_classify_sync, data)


def _prop_mount_classify_sync(data: Any) -> Dict[str, Any]:
    """The blocking body of ``prop_mount_classify`` — runs in the threadpool."""
    from app.core.props_mount import classify_mounts
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    raw = data.get("prop_ids")
    if raw is not None and not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="prop_ids must be a list")
    ids = [str(pid) for pid in raw] if isinstance(raw, list) else None
    try:
        result = classify_mounts(ids)
    except Exception as e:  # noqa: BLE001 — everything that fails here is the LLM hop
        # Only raised when NOT ONE batch got through (a partial run answers
        # normally and reports its failures as `unresolved`). It is an upstream
        # failure, not a defect of this request: 502 with the message, because
        # a bare 500 leaves the admin with "Internal Server Error" and no idea
        # whether to retry or to fix the routing.
        logger.exception("mount classification failed")
        raise HTTPException(
            status_code=502,
            detail=f"Mount classification failed: {e}") from e
    # An empty SELECTION is the only way both counts come back at zero: a
    # selection the model answered nothing for leaves its ids in `unresolved`.
    if not result["classified"] and not result["unresolved"]:
        raise HTTPException(status_code=409,
                            detail="No props to classify.")
    return result


@router.get("/props/{prop_id}/export")
def export_prop_route(prop_id: str,
                      _: Dict[str, Any] = Depends(require_admin)) -> StreamingResponse:
    """Streams a single-prop ZIP — the prop's export set
    (``props.export_files``), the same one the marketplace publishes."""
    from app.core.content_io import export_prop_to_zip
    from app.core.props import safe_prop_id
    try:
        zip_bytes = export_prop_to_zip(prop_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    # The normalized id in the header — the raw path segment never reaches it.
    pid = safe_prop_id(prop_id)
    return StreamingResponse(
        io.BytesIO(zip_bytes),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="prop_{pid}.zip"'},
    )


@router.get("/props/{prop_id}")
def prop_detail(prop_id: str) -> Dict[str, Any]:
    """Full detail of ONE prop."""
    from app.core.props import get_prop
    prop = get_prop(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail="Prop not found")
    return {"prop": prop}


@router.post("/props/{prop_id}")
async def prop_update(prop_id: str, request: Request) -> Dict[str, Any]:
    """Update the PROP's own fields (body: {name?, category?, tags?,
    sway_factor?, slots?, mount?, area_defaults?}). `sway_factor` at its
    default 1.0 (and any junk) clears the key rather than storing it.
    `mount` is one of floor / wall / ceiling / surface — an unknown kind is a
    400 naming them, `""` clears the field back to unclassified, and any
    value written here confirms it (the classifier's `mount_suggested` mark
    goes). `area_defaults`
    (`{"<area id>": {"preset": "glass"}}`) is checked against the prop's
    picture areas — an unknown area or preset is a 400.

    `slots` is the list of fillable surfaces of the mesh
    (`[{name, kind: "image"|"material"}, …]`, `props.detect_slots` reads a
    first draft off the model's material names). A malformed list is a 400,
    and storing one signs it as the admin's — the model import never overwrites
    it again.

    Size, description, ground offset and markers are NOT here any more
    (2026-08-25): they belong to the model VARIANT and are written through
    `/world/props/{id}/variants/{i}/…`. A body that still names one of them is
    a 400 that says which route owns it — a silently ignored key would report
    "Saved" over a value that reached nothing."""
    data = await request.json()
    return await asyncio.to_thread(_prop_update_sync, prop_id, data)


def _prop_update_sync(prop_id: str, data: Any) -> Dict[str, Any]:
    """The blocking body of ``prop_update`` — runs in the threadpool."""
    from app.core.props import update_prop, PropDocumentInvalid
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        prop = update_prop(prop_id, data)
    except PropDocumentInvalid as e:
        raise HTTPException(status_code=422, detail={"issues": e.issues})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not prop:
        raise HTTPException(status_code=404, detail="Prop not found")
    return {"status": "ok", "prop": prop}


@router.post("/props/{prop_id}/bulk")
async def prop_bulk_update(prop_id: str, request: Request) -> Dict[str, Any]:
    """Compare-and-write fields/actions and UID-keyed bindings.

    ``base_revision`` is mandatory. Stale drafts return 409; invalid author
    documents return 422 with structured issues, without partial writes.
    File operations remain immediate.
    """
    data = await request.json()
    return await asyncio.to_thread(_prop_bulk_update_sync, prop_id, data)


def _prop_bulk_update_sync(prop_id: str, data: Any) -> Dict[str, Any]:
    """The blocking body of ``prop_bulk_update`` — runs in the threadpool."""
    from app.core.props import (bulk_update, list_variants,
                                PropRevisionConflict, PropDocumentInvalid)
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    if not isinstance(data.get("base_revision"), str) or not data["base_revision"]:
        raise HTTPException(status_code=422, detail={"issues": [{
            "path": "base_revision", "code": "required", "severity": "error",
            "message": "A base revision is required"}]})
    try:
        prop = bulk_update(prop_id, data.get("general"), data.get("variants"),
                           base_revision=data.get("base_revision"),
                           **({"actions": data["actions"]} if "actions" in data else {}))
    except PropRevisionConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except PropDocumentInvalid as e:
        raise HTTPException(status_code=422, detail={"issues": e.issues})
    except ValueError as e:
        raise HTTPException(status_code=422, detail={"issues": [{
            "path": "", "code": "invalid_patch", "message": str(e), "severity": "error"}]})
    if not prop:
        raise HTTPException(status_code=404, detail="Prop not found")
    return {"status": "ok", "prop": prop, "revision": prop["revision"],
            "variants": list_variants(prop["id"])}


@router.post("/props/{prop_id}/generate")
async def prop_regenerate(prop_id: str, request: Request) -> Dict[str, Any]:
    """Re-run the source→mesh chain for an EXISTING prop (body:
    {prompt?, negative?, image_backend?, mesh_backend?, face_num?,
    texture_size?, tier?, lod_faces?, view?, front_reference?, views?} — empty
    prompt = composed from the stored description/name).
    ``lod_faces`` asks the mesh alias for a reduced
    stage of the same bake, which lands as the ``low`` variant; it is
    three-valued (ruling V9, :func:`_mesh_lod`) — absent lets the target
    variant's own ``target_faces_low`` decide, ``[]`` is the caller's explicit
    "no stage". ``mesh_only`` re-meshes the
    existing source image; ``image_only`` renders a new source image and
    stops (re-meshing is its own step). ``view`` names which of the four views
    an ``image_only`` run renders (default the front), ``front_reference``
    slots that variant's front image as its appearance reference, and ``views``
    lists the extra views a MESH run sends along to the mesh alias. Background
    job — poll /world/props for pending."""
    from app.core.props import get_prop
    if not get_prop(prop_id):
        raise HTTPException(status_code=404, detail="Prop not found")
    data = await request.json() if (request.headers.get("content-length") or "0") != "0" else {}
    if not isinstance(data, dict):
        data = {}
    if bool(data.get("mesh_only")) and bool(data.get("image_only")):
        raise HTTPException(status_code=400,
                            detail="mesh_only and image_only are exclusive")
    view, front_reference, reference_variant, views = _view_args(data)
    await _require_prop_picks(data)
    if not _start_prop_generation(prop_id, data,
                              prompt=str(data.get("prompt") or ""),
                              negative=str(data.get("negative") or ""),
                              image_backend_glob=str(data.get("image_backend") or "").strip(),
                              mesh_backend_glob=str(data.get("mesh_backend") or "").strip(),
                              face_num=_mesh_int(data.get("face_num")) or None,
                              texture_size=_mesh_int(data.get("texture_size")) or None,
                              mesh_only=bool(data.get("mesh_only")),
                              image_only=bool(data.get("image_only")),
                              tier=_tier(data.get("tier")),
                              lod_faces=_mesh_lod(data),
                              view=view,
                              front_reference=front_reference,
                              reference_variant=reference_variant,
                              views=views):
        return {"status": "already_running"}
    return {"status": "generating"}


def _surface_variant(raw: Any) -> Optional[int]:
    """The STORE index a surface request names, or None for "every active
    variant" — the ONE reading both surface routes share (body field for the
    bake, query parameter for the delete), so the two never disagree about
    what a variant is.

    Variant 0 is the PRIMARY variant, a real index — only an absent or empty
    value means "every active variant". NOT ``_mesh_int``: that one is a
    tolerant reader for optional mesh dials, where 0 and "unset" mean the same
    thing and nonsense clamps to 0 — here 0 IS a variant, so a negative or
    non-numeric index would silently work on the primary variant instead of
    saying that the request made no sense (T8).
    """
    if raw is None or raw == "":
        return None
    # A whole number and nothing else: a bool is not an index, "2.5" is not
    # an index, and a JSON 2.0 is one only because it names no other.
    try:
        if isinstance(raw, bool):
            raise ValueError("bool is not an index")
        variant = int(raw)
        if variant != float(raw) or variant < 0:
            raise ValueError("not a store index")
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=400,
            detail="variant must be a store index >= 0 (or absent for "
                   "every active variant)")
    return variant


@router.post("/props/{prop_id}/surface")
async def prop_surface(prop_id: str, request: Request,
                       _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Bake (or re-bake) a prop's walkable surface in the background (body:
    {variant?} — the STORE index of ONE variant; absent/empty = every active
    one). ``force``: the admin asked for it, so a surface that is already valid
    is baked again rather than skipped. Answers immediately — the bake waits
    for its own Blender slot, so there is no busy state to report."""
    from app.core.props import bake_surfaces, get_prop
    if not get_prop(prop_id):
        raise HTTPException(status_code=404, detail="Prop not found")
    data = await request.json() if (request.headers.get("content-length") or "0") != "0" else {}
    if not isinstance(data, dict):
        data = {}
    bake_surfaces(prop_id, _surface_variant(data.get("variant")),
                  background=True, force=True)
    return {"queued": True}


@router.delete("/props/{prop_id}/surface")
def prop_surface_delete(prop_id: str, variant: Optional[str] = None,
                        _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Remove a prop variant's baked walkable surface (``?variant=<store
    index>``; absent = every active variant).

    ``{deleted, surface_status}`` — whether a lattice was there and is gone,
    and what the panel shows now (which is "missing" either way; the panel
    takes the state from the answer instead of guessing it).

    409 while a bake of this prop runs: that job writes the file again the
    moment its Blender run returns, so a delete beside it would be undone
    without a word. ``variant`` is a raw string on purpose — the shared
    reading answers a bad index with 400, not with FastAPI's 422 for the
    query type.
    """
    from app.core.props import (SurfaceBakeRunning, delete_surface_for,
                                get_prop, surface_status_for)
    if not get_prop(prop_id):
        raise HTTPException(status_code=404, detail="Prop not found")
    idx = _surface_variant(variant)
    try:
        deleted = delete_surface_for(prop_id, idx)
    except SurfaceBakeRunning:
        raise HTTPException(status_code=409,
                            detail="A surface bake is running for this prop")
    return {"deleted": deleted, "surface_status": surface_status_for(prop_id, idx)}


@router.post("/props/{prop_id}/rotation")
async def prop_rotation(prop_id: str, request: Request,
                        variant: Optional[int] = None,
                        filename: str = "") -> Dict[str, Any]:
    """Persist the orientation fix of ONE model FILE (body: {x,y,z} in
    degrees, free values with 0.1° resolution — the 3D client applies it on
    load). ``?variant=<store index>`` names the variant (default: the primary
    one), ``&filename=`` one of its gallery files (default: its active full
    file; a distance mesh inherits from its full file). An unknown prop,
    variant or file name is a 404. Answers ``{status, variant, filename,
    rotation, prop}``."""
    data = await request.json()
    return await asyncio.to_thread(_prop_rotation_sync, prop_id, data,
                                   variant, filename)


def _prop_rotation_sync(prop_id: str, data: Any, variant: Optional[int],
                        filename: str) -> Dict[str, Any]:
    """The blocking body of ``prop_rotation`` — runs in the threadpool."""
    from app.core.props import set_rotation
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        out = set_rotation(prop_id, data, variant=variant, filename=filename)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not out:
        raise HTTPException(status_code=404,
                            detail="Prop, variant or model file not found")
    return {"status": "ok", **out}


async def _prop_source_upload(prop_id: str, file: UploadFile,
                              variant: Any = None,
                              view: str = "front") -> Dict[str, Any]:
    """Store an uploaded image as ONE view of a variant's source image — the
    body of the source-upload route in ``routes/prop_variants.py``, which
    names the variant the admin has open. It lives here because the prop
    upload helpers (caps, image check, tiering) do.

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


# ── Picture areas (spec-picture-props.md § 2 / § 5, admin-only) ──
# The panels of a frame prop as slot materials of its GLB. Every verb that
# changes the mesh runs Blender headless (`props.detect_areas` and friends)
# and lands a NEW gallery file; the HTTP mapping is one helper for all four.

def _areas_call(fn, *args, **kwargs) -> Any:
    """ValueError -> 400; a Blender that is missing or busy -> 503 with the
    reason in `detail` (the tab shows it); a failing run -> 500."""
    from app.core.props import BlenderUnavailable
    try:
        return fn(*args, **kwargs)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except BlenderUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


def _areas_prop(prop_id: str, variant: Optional[int] = None) -> None:
    """404 for an unknown prop — and for a ``?variant=`` this prop does not
    have (spec-bild-props-v2.md E1: every areas verb works on ONE variant's
    file; ``None`` is the primary variant)."""
    from app.core.props import get_prop, list_variants
    if not get_prop(prop_id):
        raise HTTPException(status_code=404, detail="Prop not found")
    if variant is not None and not 0 <= variant < len(list_variants(prop_id)):
        raise HTTPException(status_code=404, detail="Variant not found")


@router.get("/props/{prop_id}/areas")
def prop_areas(prop_id: str, variant: Optional[int] = None,
               _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """ONE variant's picture areas (``?variant=<store index>``, default the
    primary one): ``{variant, model_file, areas: [{id, kind, size_m, normal,
    source, faces, edges}], mesh_layout: [{name, tri_count}], key_areas,
    key_areas_run, area_defaults, leaf_bbox, rotation, blender: {available,
    reason}, last_run, error, warning}`` — everything but ``key_areas`` is
    that variant's active FILE's (spec-bild-props-v2.md E1). `edges` are the
    outline segments in model metres (glTF y-up), `mesh_layout` the R1
    face-index order the polygon pick has to mirror. `error` is a run that
    BROKE, `warning` one that worked and found nothing to cut (the no-leaf
    note) — the tab shows them differently."""
    from app.core.props import areas_info
    _areas_prop(prop_id, variant)
    return areas_info(prop_id, variant)


@router.post("/props/{prop_id}/areas")
async def prop_areas_detect(prop_id: str, request: Request,
                            variant: Optional[int] = None,
                            _: Dict[str, Any] = Depends(require_admin)
                            ) -> Dict[str, Any]:
    """Detect, draw or adopt picture areas on ONE variant's mesh
    (``?variant=``; body: ``{mode: "auto", kinds?: ["picture", "glass",
    "leaf"]}`` — ``kinds`` is the tab's "Detect now", EXACTLY these kinds —
    or ``{mode: "manual", faces: [flat triangle index …], kind:
    "picture"|"glass"|"leaf", through?: bool}`` — ``through`` with kind
    ``leaf`` cuts the PRISM through the listed faces' footprint (spec-bild-
    props-v2.md E2: the polygon pick's back skin and edges come along) — or
    ``{mode: "adopt"}``, an area per material the slot convention names,
    E6). Blocking Blender run; answers the same payload as GET afterwards.
    503 with the reason when Blender is missing or busy."""
    # The BODY decides whether there is one, not a header a client may leave
    # off (or send chunked): Starlette caches it, so the second read is free.
    data = await request.json() if await request.body() else {}
    if not isinstance(data, dict):
        data = {}
    return await asyncio.to_thread(_prop_areas_detect_sync, prop_id, data,
                                   variant)


def _prop_areas_detect_sync(prop_id: str, data: Dict[str, Any],
                            variant: Optional[int]) -> Dict[str, Any]:
    """The blocking body of ``prop_areas_detect`` — runs in the threadpool."""
    from app.core.props import areas_info, detect_areas
    _areas_prop(prop_id, variant)
    kinds = data.get("kinds")
    if kinds is not None and not isinstance(kinds, list):
        raise HTTPException(status_code=400, detail="kinds must be a list")
    _areas_call(detect_areas, prop_id, mode=str(data.get("mode") or "auto"),
                faces=data.get("faces"), kind=str(data.get("kind") or "picture"),
                through=bool(data.get("through")), variant=variant, kinds=kinds)
    return {"status": "ok", **areas_info(prop_id, variant)}


@router.patch("/props/{prop_id}/areas/{area_id}")
async def prop_area_patch(prop_id: str, area_id: str, request: Request,
                          variant: Optional[int] = None,
                          _: Dict[str, Any] = Depends(require_admin)
                          ) -> Dict[str, Any]:
    """Change an area's kind on ONE variant's mesh (``?variant=``; body:
    ``{kind: "picture"|"glass"}``) — the material is renamed to the next free
    id of that kind in a new gallery file; the answer carries the new area
    list (the id changes)."""
    data = await request.json()
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    return await asyncio.to_thread(_prop_area_patch_sync, prop_id, area_id,
                                   data, variant)


def _prop_area_patch_sync(prop_id: str, area_id: str,
                          data: Dict[str, Any],
                          variant: Optional[int]) -> Dict[str, Any]:
    """The blocking body of ``prop_area_patch`` — runs in the threadpool."""
    from app.core.props import areas_info, rename_area_kind
    _areas_prop(prop_id, variant)
    _areas_call(rename_area_kind, prop_id, area_id, str(data.get("kind") or ""),
                variant=variant)
    return {"status": "ok", **areas_info(prop_id, variant)}


@router.delete("/props/{prop_id}/areas/{area_id}")
async def prop_area_delete(prop_id: str, area_id: str,
                           variant: Optional[int] = None,
                           _: Dict[str, Any] = Depends(require_admin)
                           ) -> Dict[str, Any]:
    """Dissolve an area of ONE variant's mesh (``?variant=``): its faces go
    back to the material they came from (atlas UVs restored), the slot
    material is gone. Blocking Blender run."""
    return await asyncio.to_thread(_prop_area_delete_sync, prop_id, area_id,
                                   variant)


def _prop_area_delete_sync(prop_id: str, area_id: str,
                           variant: Optional[int]) -> Dict[str, Any]:
    """The blocking body of ``prop_area_delete`` — runs in the threadpool."""
    from app.core.props import areas_info, delete_area
    _areas_prop(prop_id, variant)
    _areas_call(delete_area, prop_id, area_id, variant=variant)
    return {"status": "ok", **areas_info(prop_id, variant)}


@router.delete("/props/{prop_id}")
def prop_delete(prop_id: str) -> Dict[str, Any]:
    """Delete a prop (model + source + sidecar) and every WORLD PLACEMENT of
    it (§ A9a).

    The placements go with it because they can never be repaired: a placement
    without a prop renders nothing, and leaving it would only keep a slot of
    the 500-cap busy for a mesh that no longer exists."""
    from app.core.props import delete_prop
    from app.models.world_props import delete_world_props_of
    if not delete_prop(prop_id):
        raise HTTPException(status_code=404, detail="Prop not found")
    return {"status": "deleted",
            "world_props_removed": delete_world_props_of(prop_id)}


# ── Room furnishing job ("✨ Furnish", plan-room-furnish.md) ──
# Thin adapters over app/core/room_furnish.py — the whole workflow is ONE
# persisted job per room, so every route either reads its status or pushes it
# through a transition. Job errors carry their own HTTP status.
# A room id is unique within its place only, so every route on a room names the
# place too. A location's YARD (§ A13a) is the room ``__ground__``.


async def _furnish_call(fn, *args) -> Dict[str, Any]:
    """Run one furnishing job call in the default threadpool.

    The ``room_furnish`` / ``room_description_sync`` entry points are blocking:
    they issue synchronous LLM calls and wait on the provider queue, which took
    the event loop down for up to 11 s. ``asyncio.to_thread`` keeps the loop
    free; exceptions (``FurnishError``, ``HTTPException``) come back unchanged.
    """
    from app.core.room_furnish import FurnishError
    try:
        return await asyncio.to_thread(fn, *args)
    except FurnishError as e:
        raise HTTPException(status_code=e.status, detail=e.message)


async def _furnish_body(request: Request) -> Dict[str, Any]:
    if (request.headers.get("content-length") or "0") == "0":
        return {}
    try:
        data = await request.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


@router.get("/furniture-kits")
async def furniture_kit_catalog(location_id: str = "", room_id: str = "") -> Dict[str, Any]:
    """Read kit choices and missing roles off the event loop."""
    from app.core import furniture_kits, room_furnish

    def read_catalog():
        return furniture_kits.catalog(location_id or "", room_id or "",
                                      library=room_furnish._library())

    return await asyncio.to_thread(read_catalog)


_ROOM_PLACE = Query(..., alias="location_id", min_length=1)


@router.get("/rooms/{room_id}/furnish")
def furnish_status(room_id: str,
                   location_id: str = _ROOM_PLACE,
                   _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Status of the room's furnishing job: state, proposal, placements,
    error, phase_counts (placed/unplaced per mount group), progress (n/m over
    the meshes, only after accept), running/stalled. 404 = no job."""
    from app.core.room_furnish import furnish_job_id, get_status
    status = get_status(furnish_job_id(location_id, room_id))
    if not status:
        raise HTTPException(status_code=404, detail="No furnishing job for this room")
    return status


@router.post("/rooms/{room_id}/furnish/start")
async def furnish_start(room_id: str, request: Request,
                        location_id: str = _ROOM_PLACE,
                        _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Open a job and run stage 1 (furnish_needs + furnish_match) in the
    background — body (optional): {exclude: {prop_ids, categories, keywords}}
    pre-filters what the LLM gets offered as available. 409 when the room has
    no layout (the yard: the location no drawn boundary) or a job is already
    open."""
    body = await _furnish_body(request)
    from app.core.room_furnish import furnish_job_id, start
    return await _furnish_call(start, furnish_job_id(location_id, room_id), body.get("exclude"))


@router.post("/rooms/{room_id}/furnish/direct")
async def furnish_direct(room_id: str, request: Request,
                         location_id: str = _ROOM_PLACE,
                         _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Skip the LLM proposal: place ONLY admin-picked library props — body:
    {proposal: {existing: [{prop_id, count}]}}, the picker's list of library
    pieces. The job enters at placement and has nothing to generate;
    review/accept as usual."""
    body = await _furnish_body(request)
    from app.core.room_furnish import furnish_job_id, start_direct
    return await _furnish_call(start_direct, furnish_job_id(location_id, room_id), body.get("proposal") or body)


@router.post("/rooms/{room_id}/furnish/kit")
async def furnish_kit(room_id: str, request: Request,
                      location_id: str = _ROOM_PLACE,
                      _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Place tagged kit props without an LLM; review and accept as usual."""
    body = await _furnish_body(request)
    from app.core.room_furnish import furnish_job_id, start_kit
    return await _furnish_call(start_kit, furnish_job_id(location_id, room_id), body)


@router.post("/locations/{location_id}/furnish-kit")
async def furnish_building_kit(location_id: str, request: Request,
                               _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Keep deterministic building planning and its bulk write off the event loop."""
    from app.core.furnish_kit_building import furnish_location
    from app.core.room_furnish import FurnishError
    body = await _furnish_body(request)
    try:
        return await asyncio.to_thread(furnish_location, location_id,
                                       body.get("kit"), dry_run=bool(body.get("dry_run", False)))
    except FurnishError as e:
        raise HTTPException(status_code=e.status, detail=e.message)


@router.post("/rooms/{room_id}/furnish/confirm")
async def furnish_confirm(room_id: str, request: Request,
                          location_id: str = _ROOM_PLACE,
                          _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Confirm the (edited) proposal — body: {proposal: {needs: [...],
    surfaces: {...}|null}}, absent = the stored one. Starts the placement run;
    meshes are generated after accept (E6)."""
    body = await _furnish_body(request)
    from app.core.room_furnish import confirm, furnish_job_id
    return await _furnish_call(confirm, furnish_job_id(location_id, room_id), body.get("proposal"))


@router.post("/rooms/{room_id}/furnish/accept")
async def furnish_accept(room_id: str, request: Request,
                         location_id: str = _ROOM_PLACE,
                         _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Accept the proposed furnishing — body: {placements: [...]} (the ghost
    layer's CURRENT positions), absent = the solver's result. Creates the
    props that still had to be built, appends everything to layout.props and
    starts the mesh generation in the background. Answers {status, placed,
    generating, surfaces_applied, placements, revision_before, revision} —
    ``placements`` are the entries AS WRITTEN (real prop ids instead of the ghosts' ``need:<key>``), which is
    what the editor has to put into its draft; the job row survives only while
    ``generating`` > 0."""
    body = await _furnish_body(request)
    from app.core.room_furnish import accept, furnish_job_id
    return await _furnish_call(accept, furnish_job_id(location_id, room_id), body.get("placements"))


@router.post("/rooms/{room_id}/furnish/discard")
async def furnish_discard(room_id: str,
                          location_id: str = _ROOM_PLACE,
                          _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Drop the job. Generated props stay in the library. 409 while meshes of
    an accepted room are still outstanding — the placements are in the room
    already, so there is nothing to discard until they have landed."""
    from app.core.room_furnish import discard, furnish_job_id
    return await _furnish_call(discard, furnish_job_id(location_id, room_id))


@router.post("/rooms/{room_id}/furnish/reset")
async def furnish_reset(room_id: str,
                        location_id: str = _ROOM_PLACE,
                        _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Throw away a stage-1 proposal so a new one can be requested."""
    from app.core.room_furnish import furnish_job_id, reset
    return await _furnish_call(reset, furnish_job_id(location_id, room_id))


@router.post("/rooms/{room_id}/furnish/retry")
async def furnish_retry(room_id: str,
                        location_id: str = _ROOM_PLACE,
                        _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Re-enter a failed job at its persisted state."""
    from app.core.room_furnish import furnish_job_id, retry
    return await _furnish_call(retry, furnish_job_id(location_id, room_id))


@router.post("/rooms/{room_id}/furnish/continue")
async def furnish_continue(room_id: str,
                           location_id: str = _ROOM_PLACE,
                           _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Continue a job whose orchestrator thread died with the server
    (status ``stalled``). A job whose meshes all arrived while no thread was
    watching is closed instead of continued and answers
    ``{"status": "finished"}``."""
    from app.core.room_furnish import furnish_job_id, resume
    return await _furnish_call(resume, furnish_job_id(location_id, room_id))


# ── Room description ↔ inventory (E8, plan-furnish-v2.md § 2b B14b) ──
# Two steps on purpose: PROPOSE hands the admin a text, APPLY stores the one
# they read. Nothing rewrites a description on its own.


@router.post("/rooms/{room_id}/description-sync")
async def room_description_sync(room_id: str, request: Request,
                                location_id: str = _ROOM_PLACE,
                                _: Dict[str, Any] = Depends(require_admin)
                                ) -> Dict[str, Any]:
    """Propose a room description that names what really stands in the room —
    body (optional): {lang: "de"} for the answer's language. Answers
    {proposal, inventory}; NOTHING is written. 404 = no such room."""
    body = await _furnish_body(request)
    from app.core.room_description_sync import propose
    from app.core.room_furnish import furnish_job_id
    return await _furnish_call(propose, furnish_job_id(location_id, room_id), str(body.get("lang") or ""))


@router.put("/rooms/{room_id}/description")
async def room_description_write(room_id: str, request: Request,
                                 location_id: str = _ROOM_PLACE,
                                 _: Dict[str, Any] = Depends(require_admin)
                                 ) -> Dict[str, Any]:
    """Store a room description — body: {description: "..."}. The ordinary
    update path (``world.update_room_description``); the furnish dialog's
    "Apply" uses it. The answer names the place's revision before and after."""
    body = await _furnish_body(request)
    from app.core.room_description_sync import apply as apply_description
    from app.core.room_furnish import furnish_job_id
    return await _furnish_call(apply_description, furnish_job_id(location_id, room_id),
                               str(body.get("description") or ""))


# ── Map Layout Import / Export ──

@router.get("/map/export")
def export_map_layout_route(
        _: Dict[str, Any] = Depends(require_admin)) -> StreamingResponse:
    """Stream a map-layout ZIP — where every location stands, in metres."""
    from app.core.content_io import export_map_layout_to_zip
    zip_bytes = export_map_layout_to_zip()
    return StreamingResponse(
        io.BytesIO(zip_bytes),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="map_layout.zip"'},
    )


@router.post("/map/import")
async def import_map_layout_route(
    file: UploadFile = File(...),
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Apply a saved map layout. Matching is by id; ids this world does not
    have are reported as ``skipped_unknown`` and nothing is created."""
    from app.core.content_io import import_map_layout_from_zip
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Only ZIP files are allowed")
    content = await read_upload_capped(file, max_bytes=max_pack_bytes(),
                                       what="Map layout ZIP")
    try:
        return import_map_layout_from_zip(content)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── Location Import / Export ──

@router.get("/locations/{location_id}/export")
def export_location_route(location_id: str,
                          _: Dict[str, Any] = Depends(require_admin)) -> StreamingResponse:
    """Streams a single-location ZIP (DB row + rooms + gallery files)."""
    from app.core.content_io import export_location_to_zip
    try:
        zip_bytes = export_location_to_zip(location_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return StreamingResponse(
        io.BytesIO(zip_bytes),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="location_{location_id}.zip"'},
    )


@router.post("/locations/import")
async def import_location_route(
    file: UploadFile = File(...),
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Import a location ZIP. Always creates a new location (new UUID)."""
    from app.core.content_io import import_location_from_zip
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Only ZIP files are allowed")
    content = await read_upload_capped(file, max_bytes=max_pack_bytes(),
                                       what="Location ZIP")
    try:
        return import_location_from_zip(content)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/conditions/list")
def list_conditions() -> Dict[str, Any]:
    """List of all filter IDs from prompt_filters (shared + world overlay).

    The filter `id` is also the canonical condition name: as soon as it
    stands as a tag in the profile (active_conditions), the matching filter
    triggers implicitly. An additional `condition` expression on the filter
    (e.g. ``stamina<10``) acts as a second auto-trigger.

    Returns: {"conditions": [{"name": "drunk", "label": "...", "icon": "🍺"}, ...]}
    """
    return world_ops.list_condition_filters()


# === Hintergrundbilder ===

@router.head("/locations/{location_name}/background")
@router.get("/locations/{location_name}/background")
def get_location_background(
    location_name: str,
    room: str = Query("", description="Room ID for image filtering"),
    file: str = Query("", description="Concrete background file name (bg_id) — pin ONE image steadily between HUD scene tile polls")):
    """Serves the background image of a location (by ID or name).

    While a disruption/danger event with a rendered image_path is active,
    the event image is served. Within the resolve linger window, the
    resolved_image_path. Otherwise the regular location background.
    Multi-room: the swap applies to every room of the location (consistent
    with the location-wide block rule).

    ``file`` pins a concrete background image so the HUD scene tile shows
    ONE image steadily between polls, without a random pick per request.
    An active event image takes precedence and ignores ``file``.

    Day/night is deliberately NOT a query parameter: the selection asks the
    game calendar, not the browser's clock.
    """
    bg_path = world_ops.resolve_background_path(location_name, room=room,
                                                file=file)
    if not bg_path or not bg_path.exists():
        raise HTTPException(status_code=404, detail="No background image available")
    suffix = bg_path.suffix.lower()
    media_types = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp'}
    return FileResponse(
        str(bg_path),
        media_type=media_types.get(suffix, 'image/png'),
        headers={"Cache-Control": "no-cache"}
    )


@router.post("/locations/{location_name}/background/upload")
async def upload_location_background(location_name: str, request: Request) -> Dict[str, Any]:
    """Upload a location background, optionally assigned to a room.

    Multipart: image file plus optional room_id. Store in the location gallery,
    register the background and assign the room using the generation store path.
    """
    guard_content_length(request, what="Background image")
    form = await request.form()
    file = form.get("file")
    room_id = (form.get("room_id") or "").strip() if isinstance(form.get("room_id"), str) else ""
    if not file:
        raise HTTPException(status_code=400, detail="file fehlt")

    filename = getattr(file, "filename", "") or ""
    contents = await read_upload_capped(file, what="Background image")
    ensure_image(contents, filename=filename, what="Background image")
    return world_ops.save_uploaded_background(
        location_name, filename, contents, room_id)


@router.post("/locations/{location_name}/background")
async def generate_location_background(location_name: str, request: Request) -> Dict[str, Any]:
    """Generates a background image for a location (by id or name) on the
    "location" chain of the image routing."""
    try:
        data = await request.json()
        custom_prompt = data.get("prompt", "").strip()
        return await world_ops.generate_location_background(location_name, custom_prompt)
    except (HTTPException, MediaGenerationDisabled):
        # The media master switch reaches the server's 409 handler untouched.
        raise
    except Exception as e:
        logger.error("Background error: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/locations/{location_name}/background")
async def delete_location_background(request: Request, location_name: str) -> Dict[str, Any]:
    """Deletes a location's background image reference (by ID or name)."""
    data = await request.json()
    return await asyncio.to_thread(_delete_location_background_sync,
                                   location_name, data)


def _delete_location_background_sync(location_name: str,
                                     data: Any) -> Dict[str, Any]:
    """The blocking body of ``delete_location_background`` — runs in the
    threadpool."""
    try:
        user_id = data.get("user_id", "").strip()
        return world_ops.clear_location_backgrounds(location_name)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# === Location-Galerie ===

@router.get("/locations/{location_name}/gallery")
def get_location_gallery(
    location_name: str) -> Dict[str, Any]:
    """Lists all gallery images of a location (with background status)."""
    return world_ops.build_gallery_payload(location_name)


@router.get("/locations/{location_name}/gallery/{image_name}")
def get_gallery_image(
    location_name: str,
    image_name: str):
    """Returns a single gallery image."""
    if ".." in image_name or "/" in image_name:
        raise HTTPException(status_code=400, detail="Ungueltiger Dateiname")
    gallery_dir = get_gallery_dir(location_name)
    image_path = gallery_dir / image_name
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Bild nicht gefunden")
    suffix = image_path.suffix.lower()
    media_types = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp'}
    return FileResponse(
        str(image_path),
        media_type=media_types.get(suffix, 'image/png'),
        headers={"Cache-Control": "no-cache"}
    )


def _routing_character_for_caller(character: str) -> str:
    """``character`` when the requesting user may see that character's image
    routing (including its own backend match):
    an admin, or a user who has it in allowed_characters. Anyone else gets
    "" — the options are then explained without the character."""
    from app.core import users
    from app.core.auth_dependency import get_current_user_from_ctx
    if not character:
        return ""
    user = get_current_user_from_ctx()
    if not user:
        return ""
    if user.get("role") == users.ROLE_ADMIN:
        return character
    return character if character in (user.get("allowed_characters") or []) else ""


@router.get("/imagegen-options")
def get_imagegen_options(occasion: str = "", character: str = "",
                         use_source_as_reference: bool = False) -> Dict[str, Any]:
    """Available image-generation backends; with `occasion`, also what the
    image routing resolves that occasion to right now (dialog preselection).
    `character` is honoured only for an admin or a character the caller
    controls (see ``_routing_character_for_caller``), otherwise ignored."""
    from app.imagegen.occasions import UnknownOccasionError
    try:
        return world_ops.build_imagegen_options(
            occasion.strip(), _routing_character_for_caller(character.strip()),
            use_source_as_reference=use_source_as_reference)
    except UnknownOccasionError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/imagegen-enhance-prompt")
async def imagegen_enhance_prompt(request: Request) -> Dict[str, Any]:
    """Rewrite an image or video prompt via the LLM — generic (no character
    binding).

    Body: { prompt, improvement_request?, mode? }
    Returns: { prompt: "<rewritten prompt>" }

    ``mode: "pose"`` runs the LLM pose check (app/imagegen/pose_check.py) —
    the dialogs' "Check pose" button. Otherwise the prompt is changed as the
    improvement request asks; for an image prompt an empty request is a 422 —
    tidying it for the image model is Magic Prompt's job. ``mode: "video"``
    rewrites (or, without a request, optimises) an image-to-video motion
    prompt (the animate dialog) — it keeps motion,
    camera and pacing, which the image rewrite would strip. Same
    enhance_prompt function as the character/Instagram regenerate, so the
    dialogs' "Improve prompt" button uses one mechanism everywhere.

    422 when the LLM refused, lost most of the prompt or dropped a person it
    names (``image_regenerate.rewrite_rejection``) — the dialog shows the
    reason and keeps its prompt field as it was.
    """
    body = await request.json()
    prompt = (body.get("prompt") or "").strip()
    improvement_request = (body.get("improvement_request") or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt missing")
    if body.get("mode") == "pose":
        from app.imagegen.pose_check import check_pose
        return {"prompt": await asyncio.to_thread(check_pose, prompt)}
    media = "video" if body.get("mode") == "video" else "image"
    if not improvement_request and media == "image":
        raise HTTPException(status_code=422, detail="Describe the change you want.")
    from app.skills.image_regenerate import PromptRewriteRejected, enhance_prompt
    try:
        enhanced = await asyncio.to_thread(
            enhance_prompt, prompt, improvement_request, None, media=media, strict=True)
    except PromptRewriteRejected as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {"prompt": enhanced}


@router.get("/compose-cache")
def compose_cache_status(_u=Depends(require_admin)) -> Dict[str, Any]:
    """Size of the LLM prompt-compose cache (admin use-case editor)."""
    from app.core.prompt_compose_llm import cache_size
    return {"entries": cache_size()}


@router.post("/compose-cache/clear")
def compose_cache_clear(_u=Depends(require_admin)) -> Dict[str, Any]:
    """Drop every cached LLM-composed prompt — the only way to make "Compose
    with AI" start over for prompts whose inputs did not change."""
    from app.core.prompt_compose_llm import clear_cache
    return {"status": "success", "cleared": clear_cache()}


@router.post("/compose-preview")
async def compose_preview(request: Request) -> Dict[str, Any]:
    """Composes the final render prompt WITHOUT generating anything.

    Body: { use_case?, prompt_type?, subject?, location_id, room_id?, backend,
            variant_of? } — variant_of names the gallery image of a day/night variant
    Returns: { prompt, negative, warnings, use_case }

    The render dialog prefills from here, so its prompt and the batch path
    come out of the same composer (app/core/prompt_compose.py) — including
    the use-case decision, which the client no longer guesses.
    """
    data = await request.json()
    # Into a thread: resolving the scale anchor may read the building GLB.
    return await asyncio.to_thread(world_ops.compose_preview_core, data)


@router.post("/locations/{location_name}/gallery/batch")
async def generate_gallery_batch(location_name: str, request: Request) -> Dict[str, Any]:
    """Starts a batch generation of several images for a location (background task).

    Each job goes through ``generate_gallery_image`` in batch mode; without
    ``backend`` the job renders on the "location" chain of the image routing."""
    data = await request.json()
    user_id = data.get("user_id", "").strip()
    jobs = data.get("jobs", [])
    backend_name = data.get("backend", "").strip()
    loras = data.get("loras")
    model_override = data.get("model_override", "").strip()
    if not jobs:
        raise HTTPException(status_code=400, detail="No jobs given")

    location = resolve_location(location_name)
    if not location:
        raise HTTPException(status_code=404, detail=f"Location '{location_name}' not found")

    # Register every job up front as a pending tracked task so they show up
    # in the queue panel
    from app.core.task_queue import get_task_queue
    _tq = get_task_queue()
    _batch_track_ids = []
    for job in jobs:
        _tid = _tq.track_start(
            "image_gen",
            job.get("label", "Location image"),
            agent_name=location.get("name", location_name),
            start_running=False,
            makes=world_ops.gallery_makes(location, job))
        _batch_track_ids.append(_tid)

    async def _run_batch():
        for i, job in enumerate(jobs):
            _track_id = _batch_track_ids[i]
            try:
                body = {"user_id": "", "_batch_track_id": _track_id}
                if job.get("room_id"):
                    body["room_id"] = job["room_id"]
                if job.get("prompt_type"):
                    body["prompt_type"] = job["prompt_type"]
                if backend_name:
                    body["backend"] = backend_name
                if loras:
                    body["loras"] = loras
                if model_override:
                    body["model_override"] = model_override

                class _MockRequest:
                    async def json(self):
                        return body

                await generate_gallery_image(location_name, _MockRequest())
                logger.info("Batch job done: %s / %s", location.get("name"), job.get("label", ""))
            except Exception as e:
                _tq.track_finish(_track_id, error=str(e))
                logger.warning("Batch job failed: %s / %s: %s",
                               location.get("name"), job.get("label", ""), e)

    # Start the background task
    asyncio.ensure_future(_run_batch())

    return {
        "status": "started",
        "location": location.get("name"),
        "job_count": len(jobs),
    }


@router.post("/locations/{location_name}/gallery")
async def generate_gallery_image(location_name: str, request: Request) -> Dict[str, Any]:
    """Generate a new gallery image for a location (by id or name).

    Single mode (no ``_batch_track_id`` in the body) is fire-and-forget:
    up-front validation (location, an explicit backend pick) + track start,
    the heavy lifting runs as an ``asyncio.create_task``, the HTTP answer comes
    at once with ``status=started`` and ``track_id``. The UI polls the gallery
    or the queue panel for completion. ``once`` in the body refuses the request
    with 409 while a picture of this type for this place or room is being made.

    Batch mode (with a ``_batch_track_id``) stays synchronous so the batch
    handler can sequence its jobs.
    """
    try:
        data = await request.json()
        batch_track_id = data.get("_batch_track_id", "")

        # Batch mode: synchronous — the batch loop (``generate_gallery_batch``)
        # awaits every job.
        if batch_track_id:
            return await world_ops.generate_gallery_image_core(location_name, data)

        # Single mode: fire-and-forget. Validate up front so a 404/503 reaches
        # the client instead of getting lost in the background task.
        location = resolve_location(location_name)
        if not location:
            raise HTTPException(status_code=404, detail=f"Location '{location_name}' not found")
        # An explicit backend pick that is not available is the caller's
        # answer, not a background log line: 503 before any track exists
        # (the background core would refuse it only after the route had
        # already said "started").
        backend_name = str(data.get("backend") or "").strip()
        if backend_name:
            await require_explicit_backend_async(backend_name)

        from app.core.task_queue import get_task_queue
        _tq = get_task_queue()
        # Pending track (like the batch mode); the core activates it once the
        # backend is known.
        _track_id = _tq.track_start(
            "image_gen", "Location image",
            agent_name=location.get("name", location_name),
            start_running=False,
            makes=world_ops.gallery_makes(location, data),
            alone=bool(data.get("once")))
        if not _track_id:
            raise HTTPException(status_code=409, detail=BEING_MADE)
        data["_batch_track_id"] = _track_id  # the core adopts this track

        async def _bg():
            # The core finishes the adopted track in its own except blocks —
            # but an error it raises BEFORE its render phase (a backend that
            # dropped out since the check above, a failed prompt rewrite)
            # would leave the track pending forever. The safety net finishes
            # only a track that is still open, so the core's own error and
            # duration stay as it wrote them.
            try:
                await world_ops.generate_gallery_image_core(location_name, data)
            except HTTPException as he:
                logger.warning("Gallery background render refused: %s", he.detail)
                _tq.track_finish_if_open(_track_id, error=str(he.detail)[:200])
            except Exception as e:
                logger.error("Gallery background render failed: %s", e, exc_info=True)
                _tq.track_finish_if_open(_track_id, error=str(e)[:200])

        asyncio.create_task(_bg())
        return {
            "status": "started",
            "track_id": _track_id,
            "location": location["name"],
            "location_id": location.get("id", location_name),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Gallery error: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/locations/{location_name}/gallery/{image_name}")
def delete_gallery_image(
    location_name: str,
    image_name: str) -> Dict[str, Any]:
    """Deletes a gallery image (by ID or name)."""
    if ".." in image_name or "/" in image_name:
        raise HTTPException(status_code=400, detail="Ungueltiger Dateiname")
    return world_ops.delete_gallery_image(location_name, image_name)


@router.post("/locations/{location_name}/gallery/{image_name}/move")
async def move_gallery_image_route(
    location_name: str, image_name: str, request: Request) -> Dict[str, Any]:
    """Moves a gallery image to another location (file + prompt/type/meta)."""
    body = await request.json()
    return await asyncio.to_thread(_move_gallery_image_route_sync,
                                   location_name, image_name, body)


def _move_gallery_image_route_sync(location_name: str, image_name: str,
                                   body: Any) -> Dict[str, Any]:
    """The blocking body of ``move_gallery_image_route`` — runs in the
    threadpool."""
    if ".." in image_name or "/" in image_name:
        raise HTTPException(status_code=400, detail="Ungueltiger Dateiname")
    target = (body.get("target") or "").strip()
    if not target:
        raise HTTPException(status_code=400, detail="target (Ziel-Location) fehlt")
    if not resolve_location(location_name):
        raise HTTPException(status_code=404, detail="Quell-Ort nicht gefunden")
    if not resolve_location(target):
        raise HTTPException(status_code=404, detail="Ziel-Ort nicht gefunden")
    from app.models.world import move_gallery_image
    new_name = move_gallery_image(location_name, target, image_name)
    if not new_name:
        raise HTTPException(status_code=404, detail="Bild nicht gefunden / Verschieben fehlgeschlagen")
    return {"status": "success", "image": new_name, "target": target}


@router.post("/locations/{location_name}/gallery/{image_name}/room")
async def set_gallery_image_room_route(
    location_name: str,
    image_name: str,
    request: Request) -> Dict[str, Any]:
    """Sets the room of a gallery image."""
    body = await request.json()
    return await asyncio.to_thread(_set_gallery_image_room_route_sync,
                                   location_name, image_name, body)


def _set_gallery_image_room_route_sync(location_name: str, image_name: str,
                                       body: Any) -> Dict[str, Any]:
    """The blocking body of ``set_gallery_image_room_route`` — runs in the
    threadpool."""
    user_id = body.get("user_id", "").strip()
    room_id = body.get("room", "").strip()
    if ".." in image_name or "/" in image_name:
        raise HTTPException(status_code=400, detail="Ungueltiger Dateiname")
    return world_ops.assign_gallery_image_room(location_name, image_name, room_id)


@router.post("/locations/{location_name}/gallery/{image_name}/type")
async def set_gallery_image_type_route(
    location_name: str,
    image_name: str,
    request: Request) -> Dict[str, Any]:
    """Sets the type of a gallery image (day/night/map or empty)."""
    body = await request.json()
    return await asyncio.to_thread(_set_gallery_image_type_route_sync,
                                   location_name, image_name, body)


def _set_gallery_image_type_route_sync(location_name: str, image_name: str,
                                       body: Any) -> Dict[str, Any]:
    """The blocking body of ``set_gallery_image_type_route`` — runs in the
    threadpool."""
    user_id = body.get("user_id", "").strip()
    image_type = body.get("type", "").strip()
    if ".." in image_name or "/" in image_name:
        raise HTTPException(status_code=400, detail="Ungueltiger Dateiname")
    return world_ops.assign_gallery_image_type(location_name, image_name, image_type)


@router.post("/locations/{location_name}/gallery/{image_name}/time-variant")
async def generate_time_variant(
    location_name: str,
    image_name: str,
    request: Request) -> Dict[str, Any]:
    """Creates a day or night variant from an existing image via img2img (reference image).

    Uses a reference-capable image backend with the original image as reference:
    the body's 'backend' (explicit, no fallback) or else the "timevariant"
    chain of the image routing. Body parameter 'target_type': 'night'
    (default) or 'day'; optional 'prompt' (absent = the one
    ``/world/compose-preview`` shows for ``variant_of``) and 'loras'.
    """
    try:
        body = await request.json()
        target_type = body.get("target_type", "night").strip()
        backend_name = body.get("backend", "").strip()
        custom_prompt = body.get("prompt", "").strip()
        if target_type not in ("day", "night"):
            raise HTTPException(status_code=400, detail="target_type must be 'day' or 'night'")
        if ".." in image_name or "/" in image_name:
            raise HTTPException(status_code=400, detail="Invalid file name")

        return await world_ops.generate_time_variant_core(
            location_name, image_name, target_type=target_type,
            backend_name=backend_name, custom_prompt=custom_prompt,
            loras=[{"name": l["name"].strip(), "strength": float(l.get("strength") or 1.0)}
                   for l in (body.get("loras") or [])
                   if isinstance(l, dict) and str(l.get("name") or "").strip() not in ("", "None")])
    except (HTTPException, MediaGenerationDisabled):
        # The media master switch reaches the server's 409 handler untouched.
        raise
    except Exception as e:
        logger.error("Time variant error: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/locations/{location_id}/prompt-changed")
async def set_prompt_changed_flag(
    location_id: str,
    request: Request) -> Dict[str, Any]:
    """Sets or clears the prompt_changed flag of a location or a room.

    Body: {"user_id": "...", "room_id": "..." (optional), "value": true/false}
    Without room_id the flag is set/cleared on the location level.
    """
    body = await request.json()
    return await asyncio.to_thread(_set_prompt_changed_flag_sync,
                                   location_id, body)


def _set_prompt_changed_flag_sync(location_id: str,
                                  body: Any) -> Dict[str, Any]:
    """The blocking body of ``set_prompt_changed_flag`` — runs in the
    threadpool."""
    try:
        user_id = body.get("user_id", "").strip()
        room_id = body.get("room_id", "").strip()
        value = body.get("value", False)
        return world_ops.set_location_prompt_changed(location_id, room_id, value)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("prompt-changed Fehler: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


# === Messaging-Frame (Phone-Chat-Layout) ===

@router.get("/messaging-frame")
def get_messaging_frame() -> Dict[str, Any]:
    """Returns the frame status + bbox metadata for the frontend composite.

    Returns:
        {has_frame, path, bbox, frame_size, prompt, backend, generated_at}
        or {has_frame: False} when not generated yet.
    """
    from app.core.messaging_frame import has_frame, load_frame_meta
    if not has_frame():
        return {"has_frame": False}
    meta = load_frame_meta() or {}
    return {
        "has_frame": True,
        "url": "/world/messaging-frame.png",
        **meta,
    }


@router.get("/messaging-frame.png")
def get_messaging_frame_image() -> FileResponse:
    """Returns the processed frame image (PNG with a transparent display area)."""
    from app.core.messaging_frame import get_frame_path, has_frame
    if not has_frame():
        raise HTTPException(status_code=404, detail="Frame nicht generiert")
    return FileResponse(str(get_frame_path()), media_type="image/png")


@router.post("/messaging-frame/generate")
async def post_messaging_frame_generate(request: Request) -> Dict[str, Any]:
    """Regenerates the messaging frame via image_skill.

    Body: {"prompt": "...", "backend": "Together-Fast" (optional)}

    Pipeline: image_skill.generate -> rembg (outside) -> chroma key (green) -> bbox.
    Runs synchronously in the worker thread (may take 30-90 s depending on the backend).
    """
    body = await request.json()
    prompt = (body.get("prompt") or "").strip()
    target = (body.get("target") or "").strip()  # backend-name glob, or empty = auto
    if not prompt:
        raise HTTPException(status_code=400, detail="Prompt missing")
    from app.core.messaging_frame import generate_frame
    result = await asyncio.to_thread(generate_frame, prompt, target)
    if result.get("status") != "ok":
        raise HTTPException(status_code=500, detail=result.get("error", "Generation failed"))
    return result


@router.delete("/messaging-frame")
def delete_messaging_frame() -> Dict[str, Any]:
    """Deletes the current frame (the frontend falls back to the CSS default)."""
    from app.core.messaging_frame import get_frame_path, get_frame_meta_path
    for p in (get_frame_path(), get_frame_meta_path()):
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass
    return {"status": "deleted"}


# Model-owned room water uses the same owner/file/fix as room surfaces.
def _room_water_model(location_id: str, room_id: str):
    from app.core.location_model3d import (find_building_model, read_sidecar,
                                           surface_target_m)
    _require_room(location_id, room_id)
    mp = find_building_model(location_id, room_id)
    if not mp:
        raise HTTPException(status_code=404, detail="No model")
    return mp, read_sidecar(mp).get("rotation"), surface_target_m(location_id, room_id, mp), "xz"


@router.get("/locations/{location_id}/rooms/{room_id}/model3d/water")
def room_model3d_water(location_id: str, room_id: str,
                       _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    from app.core.model_water import read_water, water_status
    mp, rot, _target, _measure = _room_water_model(location_id, room_id)
    return {**water_status(mp, rot), "water": read_water(mp, rot)}


@router.post("/locations/{location_id}/rooms/{room_id}/model3d/water/detect")
def room_model3d_water_detect(location_id: str, room_id: str, wait: bool = False,
                              _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    from app.core.model_water import request_detection
    return request_detection(lambda: _room_water_model(location_id, room_id), wait=wait)


@router.patch("/locations/{location_id}/rooms/{room_id}/model3d/water")
async def room_model3d_water_patch(location_id: str, room_id: str, request: Request,
                                  _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    from app.core.model_water import patch_water
    mp, rot, _target, _measure = _room_water_model(location_id, room_id)
    try:
        water = await asyncio.to_thread(patch_water, mp, rot, await request.json())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"status": "valid", "water": water}
