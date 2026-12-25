"""The finish gate for temporary NPCs: no face, no mesh, no world.

plan-npc-leben § 0 A. A temporary NPC used to appear on the map the moment its
character sheet existed — a nameplate with no portrait, no 3D figure and, often
enough, no outfit text for the image prompts to work from. This module is the
ONE place that decides whether an NPC is finished, plus the queue job that
finishes it.

Four criteria, and every one of them is checked at the CONSUMER (see
feedback_pruefe_am_verbraucher — a profile field that says "face.png" proves
nothing, the file behind it does):

* ``profile_image`` — the profile field is set AND the file is on disk;
* ``model3d`` — a mesh exists for the EXACTLY worn outfit signature
  (``find_model3d(name, current_outfit_state(name)[2])``, never the serving
  lookup: that one falls back to other outfits and would call a foreign mesh
  "done");
* ``outfit_description`` — the free text that IS this character's wardrobe;
* ``expression`` — the selected set's DEFAULT image for the worn outfit.
  That single reusable image is what the player displays for this NPC:
  ``expression_variants_enabled: false``, so no other trigger will ever
  render one, and the profile image is deliberately not a fallback.

The flow: ``npc_ops.apply_npc`` and ``npc_pool.revive_from_pool`` ask
:func:`gate_placement` before they place. When it holds the NPC back, the
character stays ``status='pooled'`` — out of every roster, payload and earshot
list — and ONE ``npc_assets`` job is queued. The handler produces only what is
missing (so a partial failure resumes instead of starting over), re-checks the
gate and does the placement itself. The gate is switchable
(``npc.require_assets``) and template-bound (``temporary_npc``): the ordinary
cast never passes through it.
"""
from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

from app.core.log import get_logger
from app.imagegen.base import media_generation_enabled

logger = get_logger("npc_assets")

#: Queue task type of one finishing job. One job = one NPC.
TASK_TYPE = "npc_assets"

#: The finish criteria, in the order :func:`npc_assets_complete` reports them.
CRITERIA = ("profile_image", "model3d", "outfit_description", "expression")

#: Retries of ONE finishing job. The queue's own default is 0, and this job is
#: the only thing that ever places the NPC — see :func:`submit_assets_job`.
ASSET_RETRIES = 2

#: How every ``npc_pooled_reason`` THIS gate writes begins. It is what tells
#: "pooled because its assets are still rendering" apart from every other way
#: an NPC ends up in the pool (the window sweep, the TTL, a wanderer arrival,
#: the admin's Pool button) — and :func:`_place` places only the former.
GATE_REASON_PREFIX = "waiting for "


def require_assets() -> bool:
    """Whether the gate is armed (config ``npc.require_assets``, default on)."""
    from app.core import config
    value = config.get("npc.require_assets", None)
    return True if value in (None, "") else bool(value)


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------

def npc_assets_complete(name: str) -> List[str]:
    """What this NPC is still MISSING, as criterion slugs. Empty = finished."""
    from app.models.character import (get_character_images_dir,
                                      get_character_profile,
                                      get_character_profile_image)
    if not name:
        return list(CRITERIA)

    missing: List[str] = []

    image = (get_character_profile_image(name) or "").strip()
    if not image or not (get_character_images_dir(name) / image).exists():
        missing.append("profile_image")

    try:
        if _on_pipeline(name):
            if not _figure_model_ready(name):
                missing.append("model3d")
        else:
            from app.core.model3d import find_model3d
            from app.core.model_refs import current_outfit_state
            signature = current_outfit_state(name)[2]
            if not find_model3d(name, signature):
                missing.append("model3d")
    except Exception as e:  # noqa: BLE001 — an unreadable state is "not done"
        logger.debug("npc_assets_complete(%s): mesh lookup failed: %s", name, e)
        missing.append("model3d")

    profile = get_character_profile(name) or {}
    if not str(profile.get("outfit_description") or "").strip():
        missing.append("outfit_description")

    try:
        from app.core.expression_regen import expression_snapshot, get_cached_expression
        request = expression_snapshot(name)
        if get_cached_expression(request) is None:
            missing.append("expression")
    except Exception as e:  # noqa: BLE001 — an unreadable cache is "not done"
        logger.debug("npc_assets_complete(%s): variant lookup failed: %s",
                     name, e)
        missing.append("expression")

    return missing


#: Profile key of a finishing job waiting for the NPC's figure Build (Ruling A13b): ``{payload, attempts,
#: started_at}`` — the job's own payload (where to place it), how many Builds failed so far, when the first
#: started. Written by the job when it starts the Build, read by :func:`_on_build_finished` and the tick
#: :func:`resume_pending`, cleared when the job finishes or gives up. It is what survives a restart: the Build
#: is an in-memory thread, this record is not.
PENDING_KEY = "npc_assets_pending"
#: ``figure_build.start`` reason of the finisher's Builds.
BUILD_REASON = "npc_assets"
#: How a gave-up figure is shown as ``npc_pooled_reason`` (plan E5): the NPC is pool stock again, taken last.
FIGURE_FAILED_PREFIX = "figure failed: "
#: Profile key: the outfit text whose figure was given up — the start-up catch-up (:func:`catch_up_living`) does not
#: spend Builds on it again until the text changes; a finished job drops it.
FIGURE_GAVE_UP_KEY = "npc_figure_gave_up"
#: The longest a pending record may wait for its figure, Builds and restarts included, before it is given up.
PENDING_MAX_S = 2 * 3600


def _pending_record(name: str) -> Optional[Dict[str, Any]]:
    from app.models.character import get_character_profile
    record = (get_character_profile(name) or {}).get(PENDING_KEY)
    return record if isinstance(record, dict) and isinstance(record.get("payload"), dict) else None


def _write_pending(name: str, record: Optional[Dict[str, Any]], *, reason: str = "",
                   gave_up: Optional[str] = None) -> None:
    """Store (or with None: drop) the pending record under the profile lock; ``reason`` replaces a GATE
    ``npc_pooled_reason`` (the give-up of plan E5); ``gave_up`` sets :data:`FIGURE_GAVE_UP_KEY` ("" drops it,
    None leaves it)."""
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_profile, save_character_profile
    with keyed_lock("character_profile", name):
        profile = get_character_profile(name) or {}
        before = dict(profile)
        if record is None:
            profile.pop(PENDING_KEY, None)
        else:
            profile[PENDING_KEY] = record
        if reason and str(profile.get("npc_pooled_reason") or "").startswith(GATE_REASON_PREFIX):
            profile["npc_pooled_reason"] = reason
        if gave_up == "":
            profile.pop(FIGURE_GAVE_UP_KEY, None)
        elif gave_up is not None:
            profile[FIGURE_GAVE_UP_KEY] = gave_up
        if profile == before:
            return
        if not save_character_profile(name, profile):
            logger.warning("npc_assets(%s): the pending record was not saved — the tick tries again", name)


def _figure_model_ready(name: str) -> bool:
    """On the base-body pipeline (Ruling A13b): the model of the figure worn NOW is served — dressed, the outfit
    model built on the current base (``find_model3d_serving`` "exact"; an earlier outfit standing in,
    "previous_dressed", is not it); undressed, the plain body itself ("base")."""
    from app.core import figure
    from app.core.model3d import find_model3d_serving
    path, match = find_model3d_serving(name)
    if path is None:
        return False
    if figure.is_dressed_free_text(name):
        return match == "exact"
    return match in ("exact", "base")


def is_awaiting_assets(name: str) -> bool:
    """True while a queued ``npc_assets`` job still owes this NPC a placement
    — or a figure Build it started does (the pending record, :data:`PENDING_KEY`).

    A held-back NPC sits in the pool, so without this question every spawn
    could claim it a SECOND time: the pending job carries the first claim's
    location, `submit` deduplicates the second one away, and the second
    claimer counts a slot filled that stays empty. Two places hold that state
    and both heal themselves: the QUEUE (once the job is gone — done or
    finally failed — the NPC is ordinary pool stock again and the next claim
    queues a fresh job) and the profile's pending record of a figure Build
    (the Build's end or the tick, :func:`resume_pending`, re-queues the job,
    or gives up after :data:`ASSET_RETRIES` failed Builds or
    :data:`PENDING_MAX_S` and drops it).
    """
    from app.core.task_queue import get_task_queue
    if not name:
        return False
    return get_task_queue().has_pending_task(TASK_TYPE, name) or _pending_record(name) is not None


def list_awaiting_assets() -> List[str]:
    """The pooled NPCs a queued job still owes a placement.

    They are neither in the world nor free pool stock, which is exactly why
    the spawn caps have to count them (``npc_spawn.alive_npc_count``): an NPC
    whose portrait is still rendering is already paid for.

    One pass: the queued jobs are read once; a pending record counts only
    when its job PLACES (``payload.place``) — a re-render of an NPC the sweep
    pooled meanwhile is owed nothing.
    """
    from app.core.task_queue import get_task_queue
    from app.models.character import list_pooled_characters
    queued = {str((t.get("payload") or {}).get("name") or "")
              for t in get_task_queue().list_tasks_of_type(TASK_TYPE)}
    out: List[str] = []
    for name in list_pooled_characters():
        if name in queued:
            out.append(name)
            continue
        record = _pending_record(name)
        if record is not None and record["payload"].get("place", True):
            out.append(name)
    return out


def submit_assets_job(name: str, location_id: str, room_id: str = "",
                      wanderer: bool = False, wander_target: str = "",
                      radius_m: float = 0,
                      home: Optional[Dict[str, Any]] = None,
                      place: bool = True) -> str:
    """Queue the finishing job for one NPC. Returns the task id ("" = deduped).

    Automatic generation work of the NPC (``character_hold``): while its
    automatic generation is paused (Ruling A42, ``generation_pause``) the job
    stays pending in the queue and runs after the Resume.

    Deduplicated per character: a second placement attempt for an NPC that is
    already being finished must not start a second run of the same three
    generations.

    ``radius_m`` and ``home`` ride along for the same reason the road does:
    the job is what places this NPC, and whether it belongs into a room,
    somewhere around the place or into a painted area is the SLOT's decision,
    made before the gate ran. ``home`` is a plain dict, so it survives the
    JSON round trip through the queue as it is.

    ``place`` is what tells the two KINDS of this job apart. The gate's job
    (True) is the only thing that will ever put its NPC on the map. The
    RE-RENDER job of :func:`on_outfit_description_changed` (False) renders new
    assets for an NPC that is already standing somewhere — it must never place
    anybody, because between the edit and the worker picking the job up the
    NPC may have been pooled by the window sweep, by the TTL or by a wanderer
    arrival, and placing it would resurrect it at the edit-time location, with
    the edit-time TTL and no home.

    ``max_retries`` is set EXPLICITLY, because the queue's own default is 0
    (``task_queue.MAX_RETRIES_DEFAULT``) and this job is the only thing that
    will ever place the NPC. A `+ New NPC` NPC has no slot that would notice
    and re-queue it: after one transient backend outage it would sit in the
    pool until some wanderer spawn takes it as "any pooled NPC" and revives
    it at a random origin — the admin's placement silently lost.
    """
    from app.core.task_queue import get_task_queue
    return get_task_queue().submit(
        TASK_TYPE,
        {"name": name, "location_id": location_id, "room_id": room_id,
         "wanderer": bool(wanderer), "wander_target": wander_target or "",
         "radius_m": float(radius_m or 0), "home": home or None,
         "place": bool(place)},
        queue_name="background", agent_name=name, max_retries=ASSET_RETRIES,
        deduplicate=True, character_hold=True)


_quiet = threading.local()


@contextmanager
def quiet_profile_edits():
    """Inside: :func:`on_outfit_description_changed` queues nothing (this thread). For the boot migration
    (``npc_hair.migrate_npc_hair``): it runs before any queue handler is registered, and a submit there starts
    the workers, which fail every pending task without a handler. The NPCs it changes are caught up by
    :func:`catch_up_living` from the first periodic tick, behind the freeze / World Dev / media gates."""
    _quiet.active = True
    try:
        yield
    finally:
        _quiet.active = False


def figure_inputs(profile: Dict[str, Any]) -> str:
    """What a temporary NPC's pictures and figure are made from and a profile edit can change: the WORN outfit text
    (``outfit_renderer.free_text_outfit``) and its hair (``npc_hair.hair_text`` — the plain body's head, so a Hair
    edit names another base and orphans every model). The value :func:`on_outfit_description_changed` compares."""
    from app.core import npc_hair
    from app.core.outfit_renderer import free_text_outfit
    return f"{free_text_outfit(profile)}\nhair: {npc_hair.hair_text(profile)}"


def on_outfit_description_changed(name: str, old: str, new: str) -> Optional[str]:
    """Re-queue the finishing job after a temporary NPC was re-dressed.

    The outfit text IS this NPC's wardrobe (its template has no outfit
    system), and every asset the gate demands is keyed by it: the portrait
    prompt, the T-pose render, the mesh signature
    (``model_refs.outfit_signature``) and the default expression variant
    (``expression_regen.expression_snapshot``). So an edit orphans all of them at once
    and the NPC has to be finished again — otherwise it keeps wearing the old
    clothes in every picture until somebody pools and revives it.

    ``old``/``new`` are :func:`figure_inputs` — the WORN text (``outfit_renderer.free_text_outfit``) and
    the hair field, so a Hair edit counts too (it names another plain body), and
    flipping ``outfit_worn`` counts as a re-dressing: undressed signs
    as ``outfit_renderer.undressed_text`` ("no clothes" unless a species
    package declares its own) and owns a default expression and a mesh of its own. The
    job renders only what ``npc_assets_complete`` misses, so flipping back to
    a state that was rendered before costs nothing.

    Called from the ONE choke point every editing path runs through
    (``character.save_character_profile``). Returns the task id, or None when
    nothing was queued. Four conditions, and each of them says no for a
    different reason:

    * not a temporary NPC — a full character's wardrobe is the structured
      outfit system; this text is not what dresses it;
    * ``status != ''`` — a POOLED NPC belongs to :func:`gate_placement`,
      whose job carries the placement the pool return decided on; a job
      queued here would race it with a stale location;
    * :func:`is_awaiting_assets` — a pending job renders the CURRENT state,
      not the state its payload was written for, so the next edit rides along
      in it instead of starting a second run of the same generations;
    * the text did not really change — a profile save that leaves the
      wardrobe alone is not a re-dressing.

    The NPC is deliberately NOT pooled: it keeps standing where it stands —
    dressed in its earlier outfit's model while the new one is built
    (``find_model3d_serving`` "previous_dressed", Ruling A13b), undressed on
    its plain body, or in that dressed model until the plain body is built
    (only undressing asks for it, ``figure.needs_plain_body``) — until the new assets exist. The job starts the
    figure Build itself (``start_figure``), whatever "Build automatically" says. The orphans under the old signature
    are ``outfit_cache_gc``'s.

    THE JOB IS QUEUED WITH ``place=False``. It renders, it does not place —
    and the location/room in its payload are only what the NPC's whereabouts
    were when the edit happened. By the time a worker picks the job up the
    window sweep, the TTL or a wanderer arrival may have pooled this NPC, and
    a placement would resurrect it: back in daylight, back at the edit-time
    location, with the pooling's TTL gone.
    """
    if not name or getattr(_quiet, "active", False):
        return None
    if (old or "").strip() == (new or "").strip():
        return None
    from app.models.character import (get_character_current_location,
                                      get_character_current_room,
                                      get_character_status, is_temporary_npc)
    if not is_temporary_npc(name):
        return None
    if get_character_status(name) != "":
        return None
    if is_awaiting_assets(name):
        logger.debug("npc_assets(%s): outfit edit rides along in the pending "
                     "job", name)
        return None
    task_id = submit_assets_job(name, get_character_current_location(name) or "",
                                get_character_current_room(name) or "",
                                place=False)
    logger.info("NPC '%s' was re-dressed or its hair changed — assets re-queued (job %s)", name,
                task_id or "(already queued)")
    return task_id or None


def gate_placement(name: str, location_id: str, room_id: str = "",
                   wanderer: bool = False, wander_target: str = "",
                   radius_m: float = 0,
                   home: Optional[Dict[str, Any]] = None) -> bool:
    """True when the NPC must NOT be placed yet — pooled, and the job queued.

    False means "place it, exactly as before": the gate is off, the character
    is not a temporary NPC, or it is already finished. The side effects
    (pooling + submit) happen only on the True branch, so a caller can treat
    this as one decision.
    """
    from app.models.character import (POOLED_STATUS, get_character_profile,
                                      is_temporary_npc, save_character_profile,
                                      set_character_status)
    if not name or not require_assets() or not is_temporary_npc(name):
        return False
    # Media generation off: nothing will ever render these assets, so holding
    # the NPC back would pool it forever and queue a job per NPC that only
    # fails. It is placed as it is, exactly like with the gate switched off.
    if not media_generation_enabled():
        logger.info("NPC '%s' placed without assets — media generation is "
                    "disabled for this world", name)
        return False
    missing = npc_assets_complete(name)
    if not missing:
        return False

    # The Game-Admin pool list renders this reason — without it a held-back
    # NPC would sit in the pool as a blank row nobody can explain.
    # Read AND write under the per-character profile lock (DATA-3): the save
    # rewrites the whole profile_json blob. Leaf span — the status write and
    # the job submission follow outside it.
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", name):
        profile = get_character_profile(name) or {}
        profile["npc_pooled_reason"] = GATE_REASON_PREFIX + ", ".join(missing)
        save_character_profile(name, profile)
    set_character_status(name, POOLED_STATUS)
    task_id = submit_assets_job(name, location_id, room_id, wanderer,
                                wander_target, radius_m, home)
    logger.info("NPC '%s' held back for %s — job %s", name,
                ", ".join(missing), task_id or "(already queued)")
    return True


# ---------------------------------------------------------------------------
# The producers
# ---------------------------------------------------------------------------

def _delivered_image(result: str) -> bool:
    """Whether the image service's answer describes a picture that exists.

    NEITHER PRODUCER RAISES. The service reports every failure as PROSE —
    "Error: backend … not available", "Fehler: Keine Instanz … (Timeout)" —
    while a delivered render always names a file path. So a path-shaped answer
    is the only "yes", and everything else is worth a WARNING with the text
    in it.
    """
    from app.core.streaming import is_error_result
    text = (result or "").strip()
    if not text or is_error_result(text):
        return False
    return "/" in text


def render_profile_image(name: str) -> str:
    """Render the NPC's portrait through the ordinary image service.

    Returns what went WRONG ("" = the service delivered), so the caller can
    carry the service's own words into the job's error — the queue panel
    shows the exception and nothing else.

    The same request the profile-image route sends (``character_ops.
    generate_profile_image_core``): the FACE prompt, the ``profile`` use-case
    for the style, ``set_profile`` so the service files it as the portrait
    itself, ``auto_enhance`` off because the face prompt IS the finished
    prompt, and the SAME render occasion — ``"profile"``, routed inside the
    service (the character's own match first, then the profile chain), so an
    NPC portrait lands on the configured backend instead of whatever the pool
    happens to pick. Blocking — this runs in a queue worker.
    """
    from app.core.character_ops import resolve_face_prompt
    from app.imagegen.service import get_image_service
    from app.models.character import get_character_profile
    from app.models.character_template import get_template

    profile = get_character_profile(name) or {}
    template = profile.get("template") or ""
    prompt = resolve_face_prompt(profile, name,
                                 get_template(template) if template else None)
    result = str(get_image_service().generate_from_input(json.dumps({
        "prompt": prompt,
        "agent_name": name,
        "auto_enhance": False,
        "set_profile": True,
        "image_use_case": "profile",
        "occasion": "profile",
    })) or "")
    if _delivered_image(result):
        logger.debug("npc_assets(%s): profile render said %s", name,
                     result[:200])
        return ""
    logger.warning("npc_assets(%s): the profile render delivered no image: %s",
                   name, result[:200] or "(nothing at all)")
    return result[:200] or "the image service answered nothing"


def render_mesh(name: str) -> str:
    """T-pose reference, then the mesh for the worn outfit. Blocking.

    Returns what went WRONG ("" = both were happy). ``generate_for_current_
    outfit`` reports a failure as ``{"ok": False, "error": …}`` instead of
    raising, and that text is the only thing that says WHY there is no mesh —
    discarding it leaves a job whose error reads "still incomplete: model3d"
    and explains nothing.
    """
    from app.core.model3d import generate_for_current_outfit
    from app.core.model_refs import generate_model_ref_images

    notes: List[str] = []
    refs = generate_model_ref_images(name, kinds=("tpose",)) or {}
    if not refs.get("tpose"):
        logger.warning("npc_assets(%s): no T-pose reference was rendered — "
                       "the mesh has no input", name)
        notes.append("T-pose: no reference render")
    result = generate_for_current_outfit(name) or {}
    if not result.get("ok"):
        error = str(result.get("error") or "mesh generation failed")
        logger.warning("npc_assets(%s): the mesh producer said %s", name, error)
        notes.append(f"mesh: {error}")
    return "; ".join(notes)[:200]


def _on_pipeline(name: str) -> bool:
    from app.core.base_body import is_base_pipeline
    return is_base_pipeline(name)


def start_figure(name: str, payload: Dict[str, Any]) -> str:
    """Start the NPC's figure Build for its worn wardrobe (Ruling A13b) and record the job's `payload` as
    pending — never wait for it: a queue worker that waits holds one of the queue's two workers for the whole
    Build. "" when the Build runs (started, kept as a follow-up, or deferred behind a base step), else what went
    wrong. The Build is MANUAL (`automatic=False`): it ignores "Build automatically" and retries cached
    chain failures — nobody clicks Build for an NPC (plan E5). A manual start refused beside a base step
    (`base_busy`) is asked again as automatic, which waits for that step instead.

    The record is written BEFORE the start, so a Build that ends at once finds it (its event would otherwise
    go unheard); a refused start drops a record this call created and keeps an older one for the tick."""
    from app.core import figure_build
    from app.core.timeutils import utc_now_iso
    previous = _pending_record(name)
    record = dict(previous or {"attempts": 0, "started_at": utc_now_iso()})
    record["payload"] = dict(payload)
    _write_pending(name, record)
    result = figure_build.start(name, reason=BUILD_REASON, automatic=False)
    if result.get("status") == "base_busy":
        result = figure_build.start(name, reason=BUILD_REASON, automatic=True)
    status = str(result.get("status") or "")
    if status not in ("started", "queued", "deferred"):
        if previous is None:
            _write_pending(name, None)
        return f"figure Build {status or 'not started'}: {result.get('reason') or 'nothing to build'}"[:200]
    logger.info("NPC '%s': figure Build %s — the job continues when it ends", name, status)
    return ""


def _build_failure(name: str) -> str:
    """The last Build's failure, as one line (`figure_build.state`)."""
    from app.core import figure_build
    failed = figure_build.state(name).get("failed") or {}
    texts = [f"{step}: {(entry or {}).get('error') or 'failed'}" for step, entry in failed.items()]
    return "; ".join(texts)[:200] or "no model after the Build"


def _pending_age_s(record: Dict[str, Any]) -> float:
    """Seconds since the record's first Build started (SYSTEM time); 0 when unreadable."""
    from app.core.timeutils import parse_iso, utc_now
    try:
        return max(0.0, (utc_now() - parse_iso(str(record.get("started_at") or ""))).total_seconds())
    except Exception:  # noqa: BLE001 — an unreadable stamp never gives up on its own
        return 0.0


def _on_build_finished(character: str = "", **_kw: Any) -> None:
    """`figure_build.BUILD_FINISHED_EVENT` (and the tick): the NPC's Build worker ended.

    - A Build of it runs again or waits (a new worker started in between): nothing — its own end comes.
    - The model of the worn figure is there: the job is queued again with its payload (it finishes, places and
      drops the record). When a job of the NPC is still queued or running, that one finishes it — the record
      stays until it does.
    - Otherwise the Build is started again. Only a Build that RECORDED a failure counts as an attempt (a restart, an
      outfit edit during the Build or a held run do not); after 1 + :data:`ASSET_RETRIES` failed Builds or
      :data:`PENDING_MAX_S` it is given up: the record goes, a held NPC shows why (`FIGURE_FAILED_PREFIX`,
      plan E5) and is pool stock again, taken last."""
    from app.core import figure_build
    name = character
    record = _pending_record(name) if name else None
    if record is None:
        return
    if figure_build.running(name) or figure_build.state(name).get("deferred"):
        return
    from app.models.character import character_row_exists, get_character_profile, is_temporary_npc
    if not character_row_exists(name):
        return
    if not is_temporary_npc(name):
        _write_pending(name, None)   # no NPC any more: nothing is owed
        return
    if "model3d" not in npc_assets_complete(name):
        payload = dict(record["payload"])
        task_id = submit_assets_job(
            name, str(payload.get("location_id") or ""), str(payload.get("room_id") or ""),
            bool(payload.get("wanderer")), str(payload.get("wander_target") or ""),
            float(payload.get("radius_m") or 0), payload.get("home") or None,
            place=bool(payload.get("place", True)))
        if task_id:
            # The queued job owes the placement from here on (`is_awaiting_assets` sees it): a job that finally
            # fails leaves ordinary pool stock behind, as before Ruling A13b.
            _write_pending(name, None)
            logger.info("NPC '%s': figure built — finishing job queued again (%s)", name, task_id)
        else:
            logger.info("NPC '%s': figure built — a job of it is still queued or running and finishes it", name)
        return
    failed = bool(figure_build.state(name).get("failed"))
    attempts = int(record.get("attempts") or 0) + (1 if failed else 0)
    age = _pending_age_s(record)
    if attempts > ASSET_RETRIES or age > PENDING_MAX_S:
        failure = _build_failure(name)
        logger.error("NPC '%s': the figure is given up (%d failed Builds, %.0f s): %s", name, attempts, age, failure)
        text = str((get_character_profile(name) or {}).get("outfit_description") or "")
        _write_pending(name, None, reason=FIGURE_FAILED_PREFIX + failure, gave_up=text)
        return
    record["attempts"] = attempts
    _write_pending(name, record)
    logger.warning("NPC '%s': no figure model after the Build (%s) — started again",
                   name, _build_failure(name) if failed else "nothing failed")
    note = start_figure(name, record["payload"])
    if note:
        logger.warning("NPC '%s': %s — the tick tries again", name, note)


def resume_pending() -> int:
    """The tick's safety net (and the restart's): every temporary NPC with a pending record whose Build is not
    running and whose job is not queued is continued as if its Build had just ended. Returns how many. One NPC's
    error never stops the others."""
    from app.core import figure_build
    from app.core.task_queue import get_task_queue
    from app.models.character import list_pooled_characters, list_temporary_npcs
    count = 0
    for name in sorted(set(list_temporary_npcs()) | set(list_pooled_characters())):
        try:
            if _pending_record(name) is None:
                continue
            if figure_build.running(name) or figure_build.state(name).get("deferred"):
                continue
            if get_task_queue().has_pending_task(TASK_TYPE, name):
                continue
            _on_build_finished(character=name)
            count += 1
        except Exception:  # noqa: BLE001
            logger.exception("npc_assets: resuming %s failed", name)
    return count


def _render_default_expression(name: str) -> str:
    """Render the template's one default image through common publication.

    This blocking producer deliberately bypasses the automatic variant gate;
    it still shares snapshot identity, render locking and completed-cache reuse.
    """
    from app.core.expression_regen import generate_expression_image, expression_snapshot
    path = generate_expression_image(expression_snapshot(name))
    if path is not None:
        logger.debug("npc_assets(%s): default variant at %s", name, path)
        return ""
    logger.warning("npc_assets(%s): the default expression variant was not "
                   "rendered", name)
    return "the generator delivered no variant"


# ---------------------------------------------------------------------------
# The job
# ---------------------------------------------------------------------------

def _place(name: str, location_id: str, room_id: str,
           radius_m: float = 0,
           home: Optional[Dict[str, Any]] = None) -> None:
    """Put the finished NPC into the world — the order of ``revive_from_pool``.

    Back into the roster BEFORE the placement: the location setter runs the
    ordinary arrival side effects, and those read the roster.

    TWO GUARDS, and they answer different questions.

    * NOT POOLED — a no-op. The NPC is already standing in the world, and
      placing it again would drag it back to wherever the payload was headed,
      hours of world time later.
    * POOLED BY SOMEBODY ELSE — also a no-op. "Pooled" alone does not mean
      "waiting for this job": between the payload being written and a worker
      picking it up, the window sweep, the TTL or a wanderer arrival may have
      pooled this NPC for reasons of their own, and placing it would resurrect
      a night NPC in daylight or an expired one immortal. Only the reason THIS
      gate writes (:data:`GATE_REASON_PREFIX`) is an invitation to place.

    The reason is popped only AFTER a successful placement, so a failed
    attempt leaves the sheet exactly as the gate pooled it and the queue's
    retry re-enters this path through the same guard.

    ``radius_m`` and ``home`` are the slot's home area, carried in the
    payload: the same helper decides room-or-point for all three placement
    paths, and an AREA home places without any location at all.

    RAISES when the placement itself fails. ``place_npc`` reports that as ""
    instead of an exception (its other two callers answer False to their own
    caller), but here the job IS the placement: swallowing it would report
    ``ok`` for an NPC that is in the roster and on no map, and this job is the
    only thing that will ever place it. The status goes back to POOLED first,
    so the NPC waits in the pool the way it did before the attempt and the
    queue's retry re-enters exactly this path.
    """
    from app.core.npc_home import place_npc
    from app.models.character import (POOLED_STATUS, get_character_profile,
                                      get_character_status,
                                      save_character_profile,
                                      set_character_status)
    if get_character_status(name) != POOLED_STATUS:
        logger.debug("npc_assets(%s): already in the world — not placed again",
                     name)
        return
    profile = get_character_profile(name) or {}
    reason = str(profile.get("npc_pooled_reason") or "")
    if not reason.startswith(GATE_REASON_PREFIX):
        logger.info("npc_assets(%s): pooled for another reason (%r) — this "
                    "job does not place it", name, reason)
        return
    from app.core.variant_gate import is_retired
    if not set_character_status(name, "") and is_retired(name):
        logger.info("npc_assets(%s): retired, it has no accepted age — not placed", name)
        return
    where = location_id or str((home or {}).get("area_id") or "")
    if (location_id or home) and not place_npc(name, location_id, room_id,
                                               radius_m, home):
        set_character_status(name, POOLED_STATUS)
        raise RuntimeError(
            f"NPC '{name}' could not be placed at {where}"
            f"{f'/{room_id}' if room_id else ''} — see the npc_home warning "
            f"for what failed")
    # …and only now is it not waiting any more. Re-read UNDER THE LOCK,
    # because `place_npc` writes the profile itself (the home stamp and the
    # position) and the save below rewrites the whole blob (DATA-3). The
    # placement stays outside the lock: it writes profiles of its own.
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("character_profile", name):
        profile = get_character_profile(name) or {}
        if profile.pop("npc_pooled_reason", None) is not None:
            save_character_profile(name, profile)


def _handle_npc_assets(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Produce the missing assets of one NPC, and place it when it is the
    GATE's job (``place``; see :func:`submit_assets_job`).

    Runs in a task-queue worker: blocking image/mesh generation belongs here,
    and an exception is the queue's own retry signal.
    """
    from app.models.character import get_character_profile, is_temporary_npc

    name = str(payload.get("name") or "").strip()
    if not name or not is_temporary_npc(name):
        return {"ok": False, "error": "not a temporary NPC", "name": name}

    location_id = str(payload.get("location_id") or "")
    room_id = str(payload.get("room_id") or "")
    # Missing = an old row still in the queue when this deploy went live, and
    # those are all gate jobs — the re-render job is the only one that says
    # False, and it says it explicitly.
    place = bool(payload.get("place", True))
    profile = get_character_profile(name) or {}
    wanderer = bool(payload.get("wanderer") or profile.get("npc_wanderer"))
    # The PAYLOAD carries the road. Both placement paths stamp the route onto
    # the profile before they ask the gate, so the job that the gate queues
    # already knows where this wanderer was headed — no worker can pick it up
    # in a window where the target is not written yet.
    wander_target = str(payload.get("wander_target") or "").strip()
    try:
        radius_m = float(payload.get("radius_m") or 0)
    except (TypeError, ValueError):
        radius_m = 0.0
    # The HOME AREA rides in the payload for the same reason (spec § E3.2) —
    # an area-anchored NPC has no location at all, so without it the job would
    # finish the assets and place nobody.
    home = payload.get("home")
    if not isinstance(home, dict) or not home:
        home = None

    missing = npc_assets_complete(name)
    if "outfit_description" in missing:
        # Nothing here can produce prose. The field is `required` in the NPC
        # template, so the generation/repair turn is what fills it — retrying
        # this job would only burn GPU time on the other two.
        logger.error("NPC '%s' has no outfit_description — cannot be finished",
                     name)
        return {"ok": False, "name": name, "missing": missing}

    # Only what is actually missing: a job that comes back after a partial
    # failure resumes instead of re-rendering what already exists.
    # The producers' own complaints are COLLECTED, because neither of them
    # raises — the error the queue panel shows is built from them below.
    notes: List[str] = []
    if "profile_image" in missing:
        logger.info("NPC '%s': rendering the profile image", name)
        note = render_profile_image(name)
        if note:
            notes.append(f"profile image: {note}")
    awaiting_figure = False
    if "model3d" in missing:
        if _on_pipeline(name):
            # Ruling A13b: the figure Build makes the plain body and, dressed, the outfit text's shape. It runs
            # beside this job; its end queues this job again (_on_build_finished).
            logger.info("NPC '%s': starting the figure Build", name)
            note = start_figure(name, payload)
            if note:
                notes.append(note)
            else:
                awaiting_figure = True
        else:
            logger.info("NPC '%s': rendering the T-pose and the mesh", name)
            note = render_mesh(name)
            if note:
                notes.append(note)
    if "expression" in missing:
        # LAST, although it needs only the outfit and never the mesh: run
        # before the mesh, a dead mesh backend would take the NPC's only
        # picture down with it. Every producer above runs off its own
        # criterion and only COLLECTS its complaint, so a failure up there
        # does not skip this one.
        logger.info("NPC '%s': rendering the default expression variant", name)
        note = _render_default_expression(name)
        if note:
            notes.append(f"expression: {note}")

    if awaiting_figure and "model3d" in npc_assets_complete(name):
        # Not a failure and not finished: the pending record carries the placement to the Build's end. (A Build
        # that already ended while the portrait and the expression rendered left the model: finished below.)
        return {"ok": True, "name": name, "awaiting_figure": True, "produced": missing,
                **({"notes": notes} if notes else {})}

    still_missing = npc_assets_complete(name)
    if still_missing:
        # Stays pooled. Raising is what hands the job back to the queue's own
        # retry mechanism (ASSET_RETRIES). The message carries the producers'
        # own words: "still incomplete: model3d" alone makes a dead backend
        # look like a mystery in the queue panel.
        detail = f" — {'; '.join(notes)}" if notes else ""
        raise RuntimeError(
            f"NPC '{name}' still incomplete after the attempt: "
            f"{', '.join(still_missing)}{detail}")

    sent = False
    if place:
        _place(name, location_id, room_id, radius_m, home)
    _write_pending(name, None, gave_up="")   # finished: no Build owes this NPC anything any more
    if place:
        if wanderer and wander_target:
            from app.core.npc_spawn import _send_wanderer
            # None (no route search could run) counts as not walking: the
            # wanderer tick retries it.
            sent = bool(_send_wanderer(name, wander_target))
        logger.info("NPC '%s' finished and placed at %s%s", name,
                    location_id or "(nowhere)", " (walking)" if sent else "")
    else:
        logger.info("NPC '%s' re-rendered after a wardrobe edit — the job "
                    "places nobody", name)
    return {"ok": True, "name": name, "location_id": location_id,
            "room_id": room_id, "produced": missing, "walking": sent,
            "placed": place}


def catch_up_living() -> int:
    """Once per start, from the first periodic tick (Ruling A13b — so never while the world is frozen or a World
    Dev run holds it): every LIVING temporary NPC whose worn figure has no model — one made before
    temporary NPCs were on the base-body pipeline is no longer served (Ruling A119), and a Build lost to a restart
    left none — gets a finishing job that places nobody (``place=False``); it starts the figure Build. Pooled NPCs
    are finished by the gate when they come back. Returns how many were queued."""
    if not require_assets() or not media_generation_enabled():
        return 0
    from app.core.task_queue import get_task_queue
    from app.models.character import (get_character_current_location, get_character_current_room,
                                      get_character_profile, list_temporary_npcs)
    queued = 0
    for name in sorted(list_temporary_npcs()):
        try:
            if (_pending_record(name) is not None or get_task_queue().has_pending_task(TASK_TYPE, name)
                    or not _on_pipeline(name) or "model3d" not in npc_assets_complete(name)):
                continue
            profile = get_character_profile(name) or {}
            if FIGURE_GAVE_UP_KEY in profile and profile[FIGURE_GAVE_UP_KEY] == str(
                    profile.get("outfit_description") or ""):
                continue   # given up for exactly this outfit text: a new text is a new try
            if submit_assets_job(name, get_character_current_location(name) or "",
                                 get_character_current_room(name) or "", place=False):
                queued += 1
        except Exception:  # noqa: BLE001 — one NPC never stops the others
            logger.exception("npc_assets: catch-up of %s failed", name)
    if queued:
        logger.info("npc_assets: %d living temporary NPC(s) without a figure model — finishing jobs queued", queued)
    return queued


_caught_up = False


def periodic_tick() -> int:
    """The periodic sub-job (``npc_assets_resume``): :func:`catch_up_living` once per process, then
    :func:`resume_pending`. Returns how many were resumed."""
    global _caught_up
    if not _caught_up:
        _caught_up = True
        try:
            catch_up_living()
        except Exception:  # noqa: BLE001 — a catch-up never takes the tick down
            logger.exception("npc_assets: catch-up failed")
    return resume_pending()


def register_npc_assets_handler() -> None:
    from app.core import figure_build, hooks
    from app.core.task_queue import get_task_queue
    get_task_queue().register_handler(TASK_TYPE, _handle_npc_assets)
    hooks.register(figure_build.BUILD_FINISHED_EVENT, _on_build_finished, tag="npc_assets")
