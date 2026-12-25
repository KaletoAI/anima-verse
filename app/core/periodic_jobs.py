"""World admin tick — the central background job for all administrative
world actions.

Several periodic tasks used to run in parallel (status, assignment expiry,
random events, relationship decay). They are consolidated into ONE tick with a
configurable interval (default 60s, ``world.admin_tick_interval_seconds``).
Sub-tasks have their own frequencies (via modulo / last-run tracking) and run
sequentially inside the tick — which removes the race conditions between the
formerly parallel tasks and gives one single place to adjust the world tick
frequency.

Sub-tasks that run per tick (each with its own sub-frequency):
    - status_tick               — apply_hourly_status_tick (internal 1h gate)
    - force_rules               — check every force rule per character (each tick)
    - assignment_expiry         — expire_overdue (each tick)
    - random_events_generate    — every 3600s
    - random_events_escalate    — every 300s
    - random_events_resolve     — every 300s
    - event_expiry              — every 60s (the events' GAME-hour TTL)
    - relationship_decay        — hourly (the handler decides per pair on the
                                  GAME clock, at least one game day apart)
    - chat_retention            — daily (SYSTEM-time storage hygiene: summarized
                                  chat rows past memory.chat_retention_days)
    - pose_animation_candidates — daily (SYSTEM-time storage hygiene: generated
                                  pose-animation variants left undecided 7 days)
    - glb_delivery_cache         — daily (unused meshopt copies after 30 SYSTEM days)
    - model_texture_copies        — every 300s, not in the first 5 minutes (JPEG delivery copies of stored models with PNG textures)
    - garment_mesh_view_cache    — daily (Wardrobe mesh-view entries of changed sources; LRU cap)
    - artefact_gc               — daily (derived 3D files no root reaches, app/core/artefact_graph.py)
    - build_export              — every 60s (a build export follows accepted World Dev
                                  runs and settled edits, once a first one was written)
    - variant_sync              — every 30s, in a variant only (it follows new exports of its base)
    - package_tick              — registered package continuations (world tick)

The tick interval is configurable in Game Admin → Settings → Server, range
10s-3600s. Jobs cannot be disabled individually — if you do not want them,
raise the interval or use the respective world pause switch.

Public API:
    start() / stop() — registered by the server.py lifespan
"""
import asyncio
from datetime import datetime

from app.core.timeutils import utc_now
from typing import Callable, Dict, List, Optional

from app.core import write_gate
from app.core.log import get_logger, swallowed

logger = get_logger("periodic_jobs")


# Default tick interval when configuration is missing or invalid.
_DEFAULT_TICK_SECONDS = 60
# Lower/upper bounds guard against broken configuration (a zero interval
# would continuously run the loop).
_MIN_TICK_SECONDS = 10
_MAX_TICK_SECONDS = 3600


def _is_paused() -> bool:
    """Mirror the default task queue's pause flag and persisted world freeze. Paused as well when one cannot be read."""
    from app.models.world import is_world_held
    if is_world_held("periodic_jobs._is_paused: world freeze"):
        return True
    try:
        from app.core.task_queue import get_task_queue
        tq = get_task_queue()
        return bool(tq and tq.is_paused("default"))
    except Exception:
        swallowed(logger, "periodic_jobs._is_paused: queue pause")
        return True


def _get_tick_interval() -> int:
    """Read ``server.world_admin_tick_interval_seconds`` from config,
    clamped to [_MIN_TICK_SECONDS, _MAX_TICK_SECONDS]."""
    try:
        from app.core import config as _cfg
        val = int(_cfg.get("server.world_admin_tick_interval_seconds")
                  or _DEFAULT_TICK_SECONDS)
    except Exception:
        val = _DEFAULT_TICK_SECONDS
    if write_gate.applies():        # a variant looks for a new export of its base every 30 s
        val = min(val, 30)
    return max(_MIN_TICK_SECONDS, min(_MAX_TICK_SECONDS, val))


# ---------------------------------------------------------------------------
# Sub-tasks run synchronously in the threadpool: their DB/disk I/O must not
# block the event loop.
# ---------------------------------------------------------------------------

def _sub_plugin_tick():
    """Resume registered package work within the normal world-pause gates."""
    from app.core.hooks import emit
    emit("world_tick")


def _sub_status_tick():
    """Apply hourly stat decay to all characters. Internal 1h gating in
    apply_hourly_status_tick — inexpensive to call every minute.

    ONE profile read per character per pass (SIM-7): the hourly tick gates on
    its RAM stamp before touching storage at all, and the condition sweep only
    needs to know whether ``active_conditions`` is empty — which the profile
    loaded here already answers.
    """
    try:
        from app.core.activity_engine import apply_hourly_status_tick, cleanup_expired_conditions
        from app.models.character import get_character_profile, list_available_characters
        for name in list_available_characters():
            try:
                apply_hourly_status_tick(name)
                # Remove expired conditions every minute, independently of
                # the hourly status gate; otherwise they expire up to an hour late.
                cleanup_expired_conditions(
                    name, profile=get_character_profile(name))
            except Exception as e:
                logger.debug("status_tick failed for %s: %s", name, e)
    except Exception as e:
        logger.debug("status_tick sub error: %s", e)


def _sub_flag_lifecycle():
    """TTL decay for package-declared state flags (flag lifecycle executor).
    Generic — flag names, prompts and TTLs come from the packages'
    plugin.yaml declarations."""
    try:
        from app.core.flag_lifecycle import decay_tick
        decay_tick()
    except Exception as e:
        logger.debug("flag_lifecycle sub error: %s", e)


def _sub_force_rules():
    """Check each character's force rules on every world-admin tick.

    Threshold changes take effect within minutes instead of waiting for
    the hourly status tick. A follower sent home leaves the party before
    starting an independent journey; followers otherwise move with their leader.
    """
    try:
        from app.models.rules import (
            check_force_rules, resolve_force_destination)
        from app.models.character import (
            list_available_characters,
            get_character_current_location, get_character_current_room,
            get_effective_activity,
            save_character_current_room,
            enter_offmap_sleep, wake_from_offmap,
            OFFMAP_SLEEP_SENTINEL,
            record_state_change)
        from app.models.account import is_player_controlled
        from app.models.character import get_character_profile
        from app.models.rules import load_rules
        # Cheap global early-out (SIM-7): with no force rule in the world the
        # per-character sweep below has nothing it could ever do, and this runs
        # on EVERY world-admin tick (min_interval 0).
        if not any(r.get("type") == "force" and r.get("condition")
                   for r in load_rules()):
            return
        for name in list_available_characters():
            try:
                if is_player_controlled(name):
                    continue  # Never force a player-controlled avatar.
                force = check_force_rules(name)
                if not force:
                    continue
                go_to = force.get("go_to") or "stay"
                dest_loc, dest_room = resolve_force_destination(name, go_to)

                # Before-snapshot: lets us tell at the end whether the rule
                # really changed anything. No change, no
                # record_state_change(forced_action) — otherwise an
                # exhaustion/wake rule spams the diary every minute.
                # ONE profile read for all three fields instead of three (SIM-7).
                _before_prof = get_character_profile(name)
                _before_loc = (get_character_current_location(
                    name, profile=_before_prof) or "").strip()
                _before_room = (get_character_current_room(
                    name, profile=_before_prof) or "").strip()
                _before_act = (get_effective_activity(
                    name, profile=_before_prof) or "").strip().lower()

                # Never save the off-map sentinel as a real location.
                # home=__offmap__ takes the character off the grid.
                if dest_loc == OFFMAP_SLEEP_SENTINEL:
                    if _before_loc:  # Only detach a character still on the map.
                        try:
                            enter_offmap_sleep(name)
                        except Exception:
                            pass
                    dest_loc = ""  # Do not write another current location.
                    dest_room = ""

                journey_started = False
                if dest_loc and dest_loc != _before_loc:
                    # Offmap characters sleep where they are. Never pull them
                    # onto the map merely because a force rule names a home.
                    from app.models.rules import check_leave
                    from app.core.travel_engine import get_journey, start_journey
                    from app.core.party_engine import is_party_follower, leave_party
                    from app.models.character import get_character_pos
                    leave_ok, _ = check_leave(name)
                    # On the map = in a location OR at a metre point in the
                    # open; only a character with neither is offmap.
                    on_map = bool(_before_loc) or get_character_pos(name) is not None
                    if on_map and leave_ok:
                        journey = get_journey(name, profile=_before_prof)
                        if journey and journey.get("target") == dest_loc:
                            continue
                        from app.core.travel_engine import (
                            ROUTE_UNAVAILABLE, plan_journey_route)
                        route_plan = None
                        if is_party_follower(name):
                            # Search the route BEFORE the follower leaves its
                            # party: a search that cannot run must leave
                            # everything as it was, the membership included.
                            # A plan that is stale by the time the journey
                            # starts is searched again inside start_journey;
                            # should THAT search be unavailable the follower
                            # has already left — the state a later successful
                            # tick produces anyway, so nothing is wrong.
                            route_plan = plan_journey_route(
                                name, dest_loc, route_priority="background")
                            if route_plan is not None and route_plan.unavailable:
                                logger.info("Force-rule journey for %s: route search "
                                            "unavailable, retried on the next tick", name)
                                continue
                            leave_party(name)
                        journey, reason = start_journey(
                            name, dest_loc, target_room=dest_room,
                            route_priority="background", route_plan=route_plan)
                        journey_started = journey is not None
                        if reason == ROUTE_UNAVAILABLE:
                            # No route search could run: the way is unknown,
                            # not blocked. Apply nothing at the origin; the
                            # rule still holds on the next tick, which asks again.
                            logger.info("Force-rule journey for %s: route search "
                                        "unavailable, retried on the next tick", name)
                            continue
                        if not journey_started:
                            logger.info("Force-rule journey failed for %s: %s", name, reason)
                    # Failed starts and confinement apply flags at the origin.
                elif dest_room and dest_room != _before_room:
                    # A room change inside the location is a walk order
                    # (plan E3 decision 10): the start is read BEFORE the setter.
                    from app.core import motion_orders
                    _walk_start = motion_orders.start_of(name, profile=_before_prof)
                    save_character_current_room(name, dest_room)
                    motion_orders.walk_room_change(name, _walk_start, reason="force_rule")

                # State flags are authoritative (is_sleeping wakes/sleeps).
                # They replace the old activity-based sleeping state.
                # Waking also restores a character from off-map sleep.
                _flags_changed = False
                _set_flags = force.get("set_flags") or {}
                if _set_flags and not journey_started:
                    from app.models.character import (
                        set_is_sleeping, set_is_wet, set_is_intimate,
                        set_decency_exempt, set_state_flag, get_state_flags)
                    # Flag-specific setters carry side effects (off-map etc.);
                    # every OTHER flag DECLARED by a skill package goes through
                    # the generic setter — values may be bool or string
                    # (value-carrying flags like body_reaction="shivering").
                    _setters = {"is_sleeping": set_is_sleeping,
                                "is_wet": set_is_wet,
                                "is_intimate": set_is_intimate,
                                "decency_exempt": set_decency_exempt}
                    _declared = set()
                    try:
                        from app.plugins.registry import flag_specs
                        _declared = {s.flag for s in flag_specs()}
                    except Exception:
                        pass
                    def _norm(v):
                        return v if isinstance(v, str) and v else bool(v)
                    _before_flags = get_state_flags(name)
                    for _fk, _fv in _set_flags.items():
                        if _norm(_before_flags.get(_fk)) == _norm(_fv):
                            continue
                        if _fk in _setters:
                            _setters[_fk](name, bool(_fv))
                        elif _fk in _declared:
                            set_state_flag(name, _fk, _norm(_fv))
                        else:
                            continue  # unknown flag — not declared anywhere
                        _flags_changed = True
                        if _fk == "is_sleeping" and not _fv:
                            try:
                                wake_from_offmap(name)
                            except Exception:
                                pass

                # Record only actual changes. The setters above changed the
                # state, so read a fresh profile once for all three fields.
                _after_prof = get_character_profile(name)
                _after_loc = (get_character_current_location(
                    name, profile=_after_prof) or "").strip()
                _after_room = (get_character_current_room(
                    name, profile=_after_prof) or "").strip()
                _after_act = (get_effective_activity(
                    name, profile=_after_prof) or "").strip().lower()
                _changed = (_before_loc != _after_loc
                            or _before_room != _after_room
                            or _before_act != _after_act
                            or _flags_changed
                            or journey_started)
                if not _changed:
                    continue

                record_state_change(
                    name, "forced_action",
                    (f"journey to {dest_loc}" if journey_started else
                     force.get("message") or force.get("rule_name") or ""),
                    metadata={"rule": force.get("rule_name", ""),
                              "go_to": go_to,
                              "flags": force.get("set_flags", {})})
                logger.info("Force-Rule %s -> %s (%s)",
                            force.get("rule_name", "?"), name, go_to)
            except Exception as _ce:
                logger.debug("force_rules check failed for %s: %s", name, _ce)
    except Exception as e:
        logger.debug("force_rules sub error: %s", e)


def _sub_assignment_expiry():
    # Unified intents: expire overdue plans.
    try:
        from app.models.intents import expire_overdue, renew_repeating, enforce_active_caps, list_intents
        expire_overdue()
        renew_repeating()
        for owner in {it["owner"] for it in list_intents(status="active") if it["owner"]}:
            enforce_active_caps(owner)
    except Exception as e:
        logger.debug("intent_expiry sub error: %s", e)


def _sub_random_events_generate():
    try:
        from app.core.random_events import check_and_generate
        check_and_generate()
    except Exception as e:
        logger.debug("random_events_generate sub error: %s", e)


def _sub_random_events_escalate():
    try:
        from app.core.random_events import check_escalation
        check_escalation()
    except Exception as e:
        logger.debug("random_events_escalate sub error: %s", e)


def _sub_random_events_resolve():
    try:
        from app.core.random_events import try_resolve_events
        try_resolve_events()
    except Exception as e:
        logger.debug("random_events_resolve sub error: %s", e)


def _sub_event_expiry():
    """Removes events whose GAME-hour TTL has run out (and their block rules).

    The expiry used to happen inside ``list_events()`` — a read path that
    wrote, and that deleted events another thread had just created
    (review 2026-09-20, DATA-2). It belongs in the tick.
    """
    try:
        from app.models.events import expire_events
        expire_events()
    except Exception as e:
        logger.debug("event_expiry sub error: %s", e)


def _sub_relationship_decay():
    """Submit the relationship decay job.

    Hourly, not daily: the decay spans are measured on the GAME clock, so a
    world with a fast tick factor (or a deliberate clock jump) must be picked
    up within the hour. The handler itself only touches a pair once a whole
    GAME day has passed since that pair's last decay stamp, so an hourly
    trigger costs nothing when the world clock barely moved — and nothing at
    all while the world is frozen, where the periodic tick is skipped anyway.
    """
    try:
        from app.core.task_queue import get_task_queue
        get_task_queue().submit(
            "relationship_decay", {}, deduplicate=True)
    except Exception as e:
        logger.debug("relationship_decay sub error: %s", e)




def _sub_chat_retention():
    """Delete summarized chat rows older than ``memory.chat_retention_days``.

    Storage hygiene on the SYSTEM clock, and the one sub-task for which a
    frozen world makes no difference in principle — nothing it deletes depends
    on the game clock moving. It is still gated by the freeze like everything
    else, because the freeze gate of this tick is GLOBAL (``_is_paused()``
    wraps the whole sub-task loop) and no hygiene job bypasses it today:
    ``reap_orphaned_avatars`` and ``lora_library_sync`` both
    simply wait. A per-job exception would be a new gate, and deferring a
    disk-space rule until the world runs again costs nothing.

    Daily: the horizon is measured in days, so a finer interval would only
    re-scan the same rows.
    """
    try:
        from app.core.chat_retention import prune_chat_messages
        prune_chat_messages()  # logs its own summary when something was deleted
    except Exception as e:
        logger.debug("chat_retention sub error: %s", e)


def _sub_screenshot_uploads():
    """Remove abandoned screenshot inputs after seven SYSTEM days."""
    try:
        from app.core.chat_ops import sweep_screenshot_uploads
        sweep_screenshot_uploads()
    except Exception as error:
        logger.debug("screenshot_uploads sub error: %s", error)


def _sub_video_webm_orphans():
    """Remove WebM companions whose MP4 is gone (daily storage hygiene)."""
    try:
        from app.core.video_webm import sweep_all_orphans
        sweep_all_orphans()
    except Exception as error:
        logger.debug("video_webm_orphans sub error: %s", error)


def _sub_artefact_gc():
    """Remove every derived 3D file no root reaches any more (daily; grace
    window on, running work protected — ``app/core/artefact_graph.py``).
    Skipped while the world is frozen, like the other hygiene jobs."""
    try:
        from app.core.artefact_graph import sweep_all
        sweep_all()
    except Exception as error:
        logger.debug("artefact_gc sub error: %s", error)


def _sub_door_models():
    """Sweep door assets unused for seven SYSTEM days."""
    try:
        from app.core.door_models import sweep_cache
        sweep_cache()
    except Exception as error:
        logger.debug("door_models sub error: %s", error)


def _sub_glb_delivery_cache():
    """Sweep unused delivery copies daily, under the normal world-pause gate."""
    try:
        from app.core.glb_delivery import sweep_cache
        sweep_cache()
    except Exception as e:
        logger.debug("glb_delivery_cache sub error: %s", e)


def _sub_model_texture_copies():
    """Smaller textures for the models stored with PNG ones (``model_texture_copies.tick``)."""
    from app.core import model_texture_copies
    model_texture_copies.tick()


def _sub_garment_mesh_view_cache():
    """Sweep stale and least-recently-used Wardrobe mesh-view cache entries daily (review 06B#5)."""
    try:
        from app.core.garment_mesh_view import sweep_cache
        sweep_cache()
    except Exception as e:
        logger.debug("garment_mesh_view_cache sub error: %s", e)


def _sub_pose_transition_candidates():
    """Remove transition candidates left undecided for seven SYSTEM days."""
    try:
        from app.core.pose_transition import sweep_candidates
        sweep_candidates()
    except Exception as exc:
        logger.debug("pose_transition_candidates sub error: %s", exc)


def _sub_pose_animation_candidates():
    """Remove generated pose-animation variants nobody chose within 7 days.

    Storage hygiene on the SYSTEM clock, gated by the global freeze like the
    other hygiene jobs (see ``_sub_chat_retention``). Daily: the horizon
    counts whole days.
    """
    try:
        from app.core.pose_animation import sweep_candidates
        sweep_candidates()  # logs its own summary when something was removed
    except Exception as e:
        logger.debug("pose_animation_candidates sub error: %s", e)


def _sub_reap_orphaned_avatars():
    """Remove avatar-only characters whose users have no valid session.
    Covers session timeout without logout; see plan-avatar-only-presence.md."""
    try:
        from app.models.account import reap_orphaned_avatars
        reaped = reap_orphaned_avatars()
        if reaped:
            logger.info("reap_orphaned_avatars: %d verwaiste Avatar(s) verschwunden", reaped)
    except Exception as e:
        logger.debug("reap_orphaned_avatars sub error: %s", e)


def _sub_session_purge():
    """Remove expired user_sessions rows hourly on the SYSTEM clock."""
    try:
        from app.core.sessions import purge_expired_sessions
        purged = purge_expired_sessions()
        if purged:
            logger.info("session_purge: %d abgelaufene Session(s) entfernt", purged)
    except Exception as e:
        logger.debug("session_purge sub error: %s", e)


def _sub_tts_cache_sweep():
    """Remove expired cached TTS audio files hourly on the SYSTEM clock."""
    try:
        from app.core.tts_service import sweep_tts_cache
        sweep_tts_cache()
    except Exception as e:
        logger.debug("tts_cache_sweep sub error: %s", e)


def _sub_day_consolidation():
    """Close a character's awake block after main sleep or a backlog fallback.

    Fold its scenes into one daily entry (history-consolidation plan, phase 2).
    Once per MIND (linked characters, ruling R4): a dormant leader counts —
    its body is acting — and a linked body never runs on its own; the mind's
    run reads every family member's trigger and scenes.
    """
    try:
        from app.core import day_consolidation as dc
        from app.core.linked_characters import mind_of
        from app.models.character import list_available_characters
        from app.models.character_template import feature_disabled
        total = 0
        minds = dict.fromkeys(mind_of(n) for n in list_available_characters(include_dormant=True))
        for name in minds:
            try:
                # A character that remembers nothing has no day to fold up —
                # and the fold is an LLM call, so the gate belongs here, not
                # at the write. Explicit "off" only: a profile without a
                # template must keep consolidating.
                if feature_disabled(name, "memory_enabled"):
                    continue
                total += dc.maybe_consolidate(name)
            except Exception as e:
                logger.debug("day_consolidation(%s) error: %s", name, e)
        if total:
            logger.info("day_consolidation: %d scenes folded into daily entries", total)
    except Exception as e:
        logger.debug("day_consolidation sub error: %s", e)


def _sub_lora_library_sync():
    """LoRA-library discovery: reconciles the instance LoRA library
    against every backend with a LoRA listing (lora_url). Adds discovered
    LoRAs, flags manual ones as missing, drops vanished untouched discoveries.
    """
    try:
        from app.core.lora_library import sync_lora_library
        sync_lora_library()  # logs its own summary when something changed
    except Exception as e:
        logger.debug("lora_library_sync sub error: %s", e)


def _sub_npc_ttl_sweep():
    """Remove temporary NPCs whose GAME-time TTL has run out.

    Game time, so a frozen world freezes the NPCs' lifetime with it; the tick
    loop is already paused while the world is frozen, which makes that
    automatic. An NPC without an ``expires_at`` stamp lives until an admin
    deletes it.

    The slot TIME WINDOW is a separate row (``_sub_npc_windows``): a TTL is
    hours long and an hourly sweep is plenty for it, a window closes at a
    named minute of the game day.
    """
    try:
        from app.core.npc_ops import sweep_expired_npcs
        removed = sweep_expired_npcs()
        if removed:
            logger.info("npc_ttl_sweep: %d expired NPC(s) removed", removed)
    except Exception as e:
        logger.debug("npc_ttl_sweep sub error: %s", e)


def _sub_npc_windows():
    """Pool the slot NPCs whose time window has closed.

    Its OWN row, not a passenger of the TTL sweep, because the two measure
    different things: the TTL is an hours-long lifetime, a window closes at a
    named minute of the game day (spec-npc-heimat-zeitfenster § E2 — "the
    robbers are gone by daylight"). The interval is REAL seconds, so a fast
    game clock makes the lag in GAME minutes larger, not smaller: at 120 s and
    a factor of 6 the robbers linger at most 12 game minutes past sunrise,
    where the TTL sweep's 3600 s would have left them standing all morning.
    """
    try:
        from app.core.npc_ops import sweep_closed_windows
        closed = sweep_closed_windows()
        if closed:
            logger.info("npc_windows: %d NPC(s) pooled, window closed", closed)
    except Exception as e:
        logger.debug("npc_windows sub error: %s", e)


def _sub_birthdays():
    """Announce the birthdays that fall on the current GAME day.

    The sweep itself is idempotent per game day (world_kv guard), so the
    5-minute rhythm here is only how fast the world notices — a birthday that
    started while the world was frozen is announced on the first tick after
    the thaw, not lost.
    """
    try:
        from app.core.birthday import run_birthday_sweep
        run_birthday_sweep()
    except Exception as e:
        logger.debug("birthdays sub error: %s", e)


def _sub_npc_wanderers():
    """Keep up to ``npc.wanderer_quota`` travelling NPCs on the roads.

    Settles arrivals (pool or turn around) and queues at most ONE top-up per
    run — the generation itself is a queue job, so a slow LLM turn never holds
    up this tick. Paused with everything else while the world is frozen.
    """
    try:
        from app.core.npc_spawn import wanderer_tick
        result = wanderer_tick()
        if result.get("arrived") or result.get("queued"):
            logger.info("npc_wanderers: %s", result)
    except Exception as e:
        logger.debug("npc_wanderers sub error: %s", e)


def _sub_auto_quests():
    """Queue at most one automatic quest job when an awake NPC stands near an avatar."""
    try:
        from app.core import quest_auto
        result = quest_auto.tick()
        if result.get("queued"):
            logger.info("auto_quests: %s", result)
    except Exception as e:
        logger.debug("auto_quests sub error: %s", e)


def _sub_quest_repeats():
    """Restart cooldown quests that are due (quest stage 5)."""
    try:
        from app.core import quest_repeat
        result = quest_repeat.tick()
        if result.get("started"):
            logger.info("quest_repeats: %s", result)
    except Exception as e:
        logger.debug("quest_repeats sub error: %s", e)


def _sub_quest_stories():
    """Safety net of the quest stories: queue the job of every running story with work."""
    try:
        from app.core import quest_story
        result = quest_story.tick()
        if result.get("queued"):
            logger.debug("quest_stories: %s", result)
    except Exception as e:
        logger.debug("quest_stories sub error: %s", e)


def _sub_prop_action_runs():
    """The scheduler step of the furniture runs (when that engine is loaded)
    and of every running pose scene (``pose_scene.advance``: free-pair beats,
    finale expiry, pending scene ends)."""
    import sys
    from app.core import pose_scene
    from app.core.timeutils import game_time
    engine = sys.modules.get("app.core.prop_action_engine")
    if engine is not None:
        engine.advance(game_time(), due_only=False)   # the full round: every live run
    pose_scene.advance(game_time())


def _sub_linked_families():
    """Exactly one present member per linked-character family
    (``linked_characters.repair_families``) — heals a family a crash, a
    manual edit or a failed step left with nobody or with two in the world."""
    from app.core.linked_characters import repair_families
    repaired = repair_families()
    if repaired:
        logger.info("Linked families repaired: %d", repaired)


def _sub_npc_assets_resume():
    """Temporary NPCs whose finishing job waits for a figure Build that is no longer running (a restart, a
    start that did not take) are continued (``npc_assets.periodic_tick``, Ruling A13b); the first run after a
    start also catches up living ones without a figure model."""
    from app.core.npc_assets import periodic_tick
    resumed = periodic_tick()
    if resumed:
        logger.info("NPC finishing resumed after a figure Build: %d", resumed)


def _sub_npc_hair_from_picture():
    """A temporary NPC whose hair field is empty gets it read off its profile picture (``npc_hair.fill_from_pictures``,
    one vision call per NPC — detached, so the short ticks after it do not wait)."""
    from app.core.npc_hair import fill_from_pictures
    filled = fill_from_pictures()
    if filled:
        logger.info("NPC hair read off profile pictures: %d", filled)


def _sub_follow_pose_expiry():
    """An NPC's follow pose after a free pair runs out (plan-folge-pose.md);
    the furniture follow runs out in the run ticker above."""
    from app.core.interaction_engine import expire_follow_poses
    expire_follow_poses()


def _sub_build_export():
    """The build export follows the build (``build_export.tick``): nothing before an admin wrote the first one."""
    from app.core import build_export
    build_export.tick()


def _sub_variant_sync():
    """A variant follows new exports of its base (``variant_sync.tick``); an ordinary world does nothing here."""
    from app.core import variant_sync
    variant_sync.tick()


# The action tick lives in its own module (candidate selection, prompt, LLM
# turn, validation, application) and brings its own error handling — this file
# only schedules it. The 60 s below are the CHECK frequency; the real rhythm is
# the per-NPC GAME cooldown `npc.action_interval_game_minutes`.
from app.core.npc_actions import _sub_npc_actions  # noqa: E402
# Director scenes (spec-npc-conversation § 4): one JSON call per due room in
# mode `scene`; per-room GAME cooldown `npc.scene_interval_game_minutes`.
from app.core.npc_scenes import _sub_npc_scenes  # noqa: E402

# The improvements queue feeds ONE step into the TaskQueue when the user has
# been idle long enough, and rescans standing entries. Its own gates
# (enabled/frozen/idle/busy) live in the engine — this file only schedules it.
from app.core.improvements.engine import periodic_tick as _sub_improvements  # noqa: E402


# Sub-task table: (callable, min_interval_seconds, label).
# min_interval_seconds = how often this sub-task should RUN. The tick itself
# fires more often; a sub-task only runs when at least min_interval_seconds
# have passed since its last run. Sub-tasks without a minimum (=0) run on
# every tick.
_SUB_TASKS: List[tuple] = [
    # (func,                         min_interval_s,        label)
    (_sub_prop_action_runs,          0,                     "prop_action_runs"),
    (_sub_linked_families,           60,                    "linked_families"),
    (_sub_follow_pose_expiry,        60,                    "follow_pose_expiry"),
    (_sub_status_tick,               60,                    "status_tick"),
    (_sub_flag_lifecycle,            60,                    "flag_lifecycle"),
    (_sub_force_rules,               0,                     "force_rules"),
    (_sub_assignment_expiry,         60,                    "assignment_expiry"),
    (_sub_plugin_tick,               30,                    "package_tick"),
    # 60s tick — the generator gates itself to one roll per GAME hour
    # (random_events._LAST_GENERATE_GAME), so events keep pace with the
    # game-clock factor instead of rolling once per REAL hour.
    (_sub_random_events_generate,    60,                    "random_events_generate"),
    (_sub_random_events_escalate,    300,                   "random_events_escalate"),
    (_sub_random_events_resolve,     300,                   "random_events_resolve"),
    # 60s — an event's TTL counts GAME hours, so with a high game factor an
    # event can expire within a minute of real time; the block rules coupled
    # to a danger event are released with it.
    (_sub_event_expiry,              60,                    "event_expiry"),
    # 3600s — GAME-clock decay: the handler gates per pair on one game day,
    # so the hourly trigger only decides how fast a clock jump is noticed.
    (_sub_relationship_decay,        3600,                  "relationship_decay"),
    # 86400s — the horizon counts whole SYSTEM days; a finer interval would
    # only re-scan the same rows for nothing.
    (_sub_door_models,               86400,                 "door_models"),
    (_sub_artefact_gc,               86400,                 "artefact_gc"),
    (_sub_glb_delivery_cache,        86400,                 "glb_delivery_cache"),
    (_sub_model_texture_copies,       300,                   "model_texture_copies"),
    (_sub_garment_mesh_view_cache,   86400,                 "garment_mesh_view_cache"),
    (_sub_chat_retention,            86400,                 "chat_retention"),
    (_sub_screenshot_uploads,        86400,                 "screenshot_uploads"),
    (_sub_video_webm_orphans,        86400,                 "video_webm_orphans"),
    (_sub_pose_transition_candidates, 86400,                "pose_transition_candidates"),
    (_sub_pose_animation_candidates, 86400,                 "pose_animation_candidates"),
    (_sub_day_consolidation,         600,                   "day_consolidation"),
    (_sub_reap_orphaned_avatars,     300,                   "reap_orphaned_avatars"),
    (_sub_session_purge,             3600,                  "session_purge"),
    (_sub_tts_cache_sweep,           3600,                  "tts_cache_sweep"),
    (_sub_lora_library_sync,         3600,                  "lora_library_sync"),
    (_sub_npc_ttl_sweep,             3600,                  "npc_ttl_sweep"),
    # 120s — a slot window closes at a named minute of the GAME day, so it
    # cannot ride along with the hourly TTL sweep (see _sub_npc_windows).
    (_sub_npc_windows,               120,                   "npc_windows"),
    (_sub_npc_wanderers,             300,                   "npc_wanderers"),
    (_sub_npc_assets_resume,         120,                   "npc_assets_resume"),
    (_sub_npc_hair_from_picture,     300,                   "npc_hair_from_picture"),
    (_sub_auto_quests,               300,                   "auto_quests"),
    (_sub_quest_stories,             60,                    "quest_stories"),
    (_sub_quest_repeats,             60,                    "quest_repeats"),
    (_sub_birthdays,                 300,                   "birthdays"),
    (_sub_npc_actions,               60,                    "npc_actions"),
    (_sub_npc_scenes,                60,                    "npc_scenes"),
    (_sub_improvements,              30,                    "improvements"),
    (_sub_build_export,              60,                    "build_export"),
    (_sub_variant_sync,              30,                    "variant_sync"),
]


# ---------------------------------------------------------------------------
# Tick-Loop
# ---------------------------------------------------------------------------

#: Sub-tasks that run while the world is frozen or the task queue paused. The
#: improvements engine applies both gates itself, and an entry the admin forced
#: with "Run now" must go on through them. ``npc_hair_from_picture`` is no simulation: an empty
#: hair field of a temporary NPC is filled in a frozen world too (user 2026-12-08); the re-finishing jobs its saves
#: queue wait in the queue like any other. ``build_export`` and ``variant_sync`` are none either: admins build in a frozen world, and a
#: sync owes the world its freeze state. ``model_texture_copies`` writes a cache, and a slot an admin names in a frozen world needs its copy anew.
_RUNS_WHILE_PAUSED = {"improvements", "npc_hair_from_picture", "build_export", "variant_sync", "model_texture_copies"}

#: Sub-tasks that run BESIDE the loop instead of inside it, each as its own
#: task with a "still running -> skip" guard. ``npc_wanderers`` bakes a
#: journey (``nav_grid`` A*) for every wanderer it sends off; the search
#: runs in the route worker process at background class, but the sub-task
#: waits for it — a route across the largest world takes up to a minute
#: (2026-11-25 measurement in ``nav_grid.NAV_MAX_EXPANSIONS``) plus the wait
#: for the one background worker — and the short state ticks after it in the
#: table must not wait for that. ``npc_hair_from_picture`` waits for one
#: queued vision call per temporary NPC with an empty hair field.
#: ``build_export`` compares every build file and may copy gigabytes, ``variant_sync`` takes that over.
#: ``model_texture_copies`` decodes and encodes every PNG of the stored models once, minutes of one CPU core.
_DETACHED = {"npc_wanderers", "npc_hair_from_picture", "build_export", "variant_sync", "model_texture_copies"}

#: A sub-task running longer than this is logged as a WARNING (seconds).
SLOW_SUB_TASK_WARN_S = 30.0

_tick_task: Optional[asyncio.Task] = None
#: label -> unix-ts of the last successful run: its end, for a detached one the pass that started it
_last_run: Dict[str, float] = {}
_detached_tasks: Dict[str, asyncio.Task] = {}


def _log_duration(label: str, duration: float) -> None:
    """One line for a slow sub-task: INFO past 5 s, WARNING past
    :data:`SLOW_SUB_TASK_WARN_S`."""
    if duration > SLOW_SUB_TASK_WARN_S:
        logger.warning("admin_tick %s took %.1fs (over %.0fs)", label,
                       duration, SLOW_SUB_TASK_WARN_S)
    elif duration > 5:
        logger.info("admin_tick %s done in %.1fs", label, duration)


async def _run_sub(func, label: str, stamp: Optional[float] = None) -> None:
    """Run one sub-task off the event loop, stamp its success (``stamp``, else now), log its time. A detached one
    ends after its pass: stamped with its end, an interval of one tick would let it run on every second pass only."""
    started = utc_now()
    try:
        await asyncio.to_thread(func)
        _last_run[label] = utc_now().timestamp() if stamp is None else stamp
    except Exception as _se:
        logger.error("admin_tick sub %s error: %s", label, _se, exc_info=True)
    _log_duration(label, (utc_now() - started).total_seconds())


async def _world_admin_tick_loop():
    """Run world-admin sub-tasks sequentially at their own frequencies — the
    :data:`_DETACHED` ones as their own task beside the loop, skipped while
    their previous run is still going."""
    # Delay the first sweep by 30s so startup does not trigger every task at
    # once and cause a CPU spike.
    try:
        await asyncio.sleep(30)
    except asyncio.CancelledError:
        return

    while True:
        try:
            interval = _get_tick_interval()
            # Reads the world DB and the task-queue DB: off the event loop.
            paused = await asyncio.to_thread(_is_paused)
            now = utc_now().timestamp()
            for func, min_iv, label in _SUB_TASKS:
                if paused and label not in _RUNS_WHILE_PAUSED:
                    continue
                last = _last_run.get(label, 0.0)
                if min_iv and (now - last) < min_iv:
                    continue
                if label in _DETACHED:
                    running = _detached_tasks.get(label)
                    if running is not None and not running.done():
                        logger.debug("admin_tick %s still running — skipped",
                                     label)
                        continue
                    _detached_tasks[label] = asyncio.create_task(
                        _run_sub(func, label, stamp=now))
                    continue
                await _run_sub(func, label)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error("admin_tick loop error: %s", e, exc_info=True)
        try:
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            return


def start() -> None:
    """Start the central world-admin tick as an asyncio task."""
    global _tick_task
    if _tick_task is not None and not _tick_task.done():
        return
    from app.core import model_texture_copies
    model_texture_copies.start()
    _tick_task = asyncio.create_task(_world_admin_tick_loop())
    logger.info("World-Admin-Tick gestartet (interval=%ds)", _get_tick_interval())


async def stop() -> None:
    global _tick_task
    if _tick_task is None:
        return
    from app.core import model_texture_copies
    model_texture_copies.stop()
    _tick_task.cancel()
    try:
        await _tick_task
    except (asyncio.CancelledError, Exception):
        pass
    _tick_task = None
    for task in _detached_tasks.values():
        task.cancel()
    _detached_tasks.clear()
    _last_run.clear()
    logger.info("World-Admin-Tick gestoppt")
