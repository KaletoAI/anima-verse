"""The orders of the free pair and the scene revisions of every pose scene
(plan E5 "Paare und Gruppen", Task 2: ``docs/superpowers/plans/
2026-12-08-client-ausfuehrung-e5.md``, decisions 1, 2, 3, 6, 8, 9, 10, 16).

A free pair (``interaction_engine.start_interaction``) is ONE motion order of
kind ``pair`` from its start to its end (decision 8): a pair in reach starts
``active`` (``issue_active``), a pose switch in place, a tempo step, a finale
or an alt half is a revision of it, its end the revision ``ended``
(decision 10). The order lives on both members' interaction blobs
(``profile["interaction"]["order"]``) and in the in-process index of
``motion_orders``. A furniture scene (a prop-action run) keeps its order on
the run (``data.order``); ``revise_scene`` revises either kind.

Every scene revision carries a FRESH ``scene.clip_s`` (the server clip clock
``pose_scene._step_clock``, stepped with the scene's clip key BEFORE the
change) at ``clip_at_motion_s`` = now (decision 3): a client that takes the
scene over later seeks once from there. Revisions are published with
``only_current`` (decision 16).

Usage (server code; every function except ``issue_active`` with
``profiles=`` is called AFTER the profile locks — ``keyed_lock._after_locks``):

    issue_active(interaction, [actor, partner], held=held, profiles=profiles)
        # inside start_interaction's lock span: the pair's first order
    revise(holder, clip_key=..., rebuild=True)   # a free pair's own revision
    revise_scene(scene_id, tempo=..., finale=(name, entry), alt=(name, alt),
                 clip_key=...)                   # any scene, free or furniture
    tempo_beat(scene_id, tempo)                  # a beat: a revision when due
    end(interaction)                             # end_interaction of a free pair
    boot(shift, alive)                           # motion_orders.boot
    seed_clock(order)                            # boot: the scene clock again

Checks: ``scripts/smoke_scene_orders.py`` part 2.
"""
from __future__ import annotations

import copy
import math

from app.core.log import get_logger

logger = get_logger(__name__)


def _now() -> float:
    from app.core import timeutils
    return float(timeutils.motion_time())


def clip_key_of(interaction: dict) -> str:
    """The clip key of a free pair's scene: ``"<pose_key>|<kind>"`` — the name
    the scene's clip clock is keyed by (``pose_scene._step_clock``)."""
    return f'{interaction.get("pose_key") or ""}|{interaction.get("kind") or ""}'


def shifted_scene(scene: dict, shift_s: float) -> dict:
    """A copy of a ``scene`` block with its motion stamps
    (``clip_at_motion_s``, every ``finales.*.started_motion_s``) moved by
    ``shift_s`` — a boot after a downtime (decision 3)."""
    moved = copy.deepcopy(scene)
    if moved.get("clip_at_motion_s") is not None:
        moved["clip_at_motion_s"] = round(float(moved["clip_at_motion_s"]) + shift_s, 3)
    for finale in (moved.get("finales") or {}).values():
        if isinstance(finale, dict) and finale.get("started_motion_s") is not None:
            finale["started_motion_s"] = round(float(finale["started_motion_s"]) + shift_s, 3)
    return moved


def seed_clock(order: dict) -> None:
    """Boot: the scene clip clock of ``order`` (it lives only in memory) where
    the order says it stands now: ``clip_s + max(0, now - clip_at) · tempo``
    (decision 3). An order without a scene seeds nothing."""
    from app.core import pose_scene
    scene = order.get("scene") if isinstance(order, dict) else None
    if not isinstance(scene, dict) or not scene.get("scene_id"):
        return
    try:
        clip_s = float(scene.get("clip_s") or 0.0)
        tempo = float(scene.get("tempo") or 1.0)
        since = max(0.0, _now() - float(scene.get("clip_at_motion_s") or 0.0))
    except (TypeError, ValueError):
        return
    pose_scene.seed_clock(scene["scene_id"], scene.get("clip_key"), clip_s + since * tempo, tempo)


# ---------------------------------------------------------------- the first order

def _role_point(anchor: dict, offset, yaw: float) -> tuple[float, float]:
    from app.core.interaction_engine import _rotate
    dx, dz = _rotate(float(offset[0]), float(offset[1]), yaw)
    return float(anchor.get("x") or 0.0) + dx, float(anchor.get("z") or 0.0) + dz


def _body(interaction: dict, names: list[str], profiles: dict, *, held: str,
          starts: dict | None = None) -> dict | None:
    """The actors, target, pair block and clip key of a free pair's order,
    read from the members' blobs (``profiles``). ``starts`` keeps the actors'
    start points of an earlier revision. None without a position."""
    from app.core import motion_orders as mo
    from app.core.animation_clips import clip_meta
    from app.core.height import height_cm
    from app.core.pose_catalog import group_of
    anchor = interaction.get("anchor") or {}
    yaw = float(anchor.get("yaw") or 0.0)
    pose = str(interaction.get("pose_key") or "")
    kind = str(interaction.get("kind") or "")
    meta = clip_meta(kind) or {}
    geometry = (meta.get("geometry") or {}).get("roles") or {}
    members = interaction.get("members") or {}
    role_of = {str(name): role for role, name in members.items()}
    actors, target = [], None
    for i, name in enumerate(names):
        profile = profiles.get(name) or {}
        start = (starts or {}).get(name)
        if start is None:
            here = mo.start_of(name, profile=profile)
            if here is None:
                return None
            if target is None:
                target = dict(location_id=here["location_id"], room_id=here["room_id"],
                              level=here["level"], floor_y=here["y"])
            start = {k: here[k] for k in ("x", "y", "z", "yaw", "room_id", "level")}
        role = role_of.get(name, "")
        offset = (geometry.get(role) or {}).get("anchor_xz_m") or (0.0, 0.0)
        x, z = _role_point(anchor, offset, yaw)
        own = profile.get("interaction") if isinstance(profile.get("interaction"), dict) else {}
        actors.append(mo.actor_row(
            name, "actor" if i == 0 else "partner", role, height_cm(profile), start,
            access=dict(x=x, y=float(start.get("y") or 0.0), z=z, yaw=math.degrees(yaw)),
            sequence=[mo.step("loop", group_of(pose), pose)],
            held=name == held, alt=str(own.get("alt") or "")))
    loop = bool(interaction.get("loop"))
    pair = mo.pair_block(interaction["id"], kind,
                         dict(x=anchor.get("x") or 0.0, z=anchor.get("z") or 0.0, yaw=yaw,
                              place_id=anchor.get("place_id") or ""),
                         loop, float(interaction.get("clip_duration_s") or 0.0),
                         interaction.get("loop_count") if loop else None)
    return dict(actors=actors, target=target, pair=pair, clip_key=clip_key_of(interaction))


def _active_order(interaction: dict, names: list[str], profiles: dict, *, held: str) -> dict | None:
    from app.core import motion_orders as mo
    from app.core import pose_scene
    from app.core import travel_engine as travel
    body = _body(interaction, names, profiles, held=held)
    if body is None:
        return None
    now = _now()
    clock = pose_scene._step_clock(interaction["id"], body["clip_key"])
    target = dict(body["target"])
    if interaction.get("invite_id"):
        target["invite_id"] = str(interaction["invite_id"])
    return mo.new_order(
        "pair", issued_s=now, eta_s=now, flip_s=now, deadline_s=mo.deadline(now, now),
        actors=body["actors"], target=target, speed_m_s=float(travel.get_travel_speed_m_s()),
        gait="walk", status="active",
        scene=mo.scene_block(interaction["id"], body["clip_key"], clock["tempo"], clock["clip_s"], now),
        pair=body["pair"])


def issue_active(interaction: dict, names: list[str], *, held: str = "",
                 profiles: dict | None = None) -> dict | None:
    """The first order of a free pair that starts in place (plan E5 decision
    7: in reach, or bound without an approach order): kind ``pair``, status
    ``active``, issued = eta = flip = now, one actor per name (the first
    ``actor``, the others ``partner``) with its ``clip_role``, ``access`` =
    its role point ``anchor + R_y(yaw)·anchor_xz_m`` and ``sequence`` =
    [loop]; ``held`` names the avatar that stays where it stands (decision 9);
    the ``scene`` block at the clip clock as it stands now (a new pair: 0),
    the ``pair`` block from the interaction. Published for every member and
    stored on each member's blob (``interaction.order``).

    ``profiles`` (``start_interaction``): the caller holds the members'
    profile locks and saves the blobs itself — the order goes on them in
    the same locked span (decision 8). Without it the locks are taken here
    and a member whose blob names another interaction is left alone (boot).
    Returns the published order, None when nothing was published."""
    from app.core.motion_orders import publish
    from app.core.interaction_engine import profile_locks
    from app.models.character import get_character_profile, save_character_profile
    names = [n for n in names if n]
    try:
        if profiles is not None:
            order = _active_order(interaction, names, profiles, held=held)
            if order is None:
                return None
            published = publish(order, names=names,
                                   locations=[order["target"].get("location_id") or ""])
            for name in names:
                profiles[name]["interaction"]["order"] = copy.deepcopy(published)
            return published
        with profile_locks(*names):
            profiles = {name: get_character_profile(name) or {} for name in names}
            if any((p.get("interaction") or {}).get("id") != interaction.get("id")
                   for p in profiles.values()):
                return None
            order = _active_order(interaction, names, profiles, held=held)
            if order is None:
                return None
            published = publish(order, names=names,
                                   locations=[order["target"].get("location_id") or ""])
            for name in names:
                profiles[name]["interaction"]["order"] = copy.deepcopy(published)
                if not save_character_profile(name, profiles[name]):
                    logger.warning("pair order %s: not stored on %s", published["order_id"], name)
            return published
    except Exception:  # noqa: BLE001 — an order never costs the pair
        logger.exception("pair order of %s failed", interaction.get("id"))
        return None


# ---------------------------------------------------------------- revisions

def _apply(order: dict, *, now: float, clip_s: float, clip_key: str | None = None,
           tempo: float | None = None, finale: tuple | None = None,
           alt: tuple | None = None, body: dict | None = None) -> dict:
    """``order`` revised: revision + 1, the scene's clip clock fresh
    (``clip_s`` at ``now``), and the changed fields only."""
    from app.core.pose_scene import clamp_tempo
    revised = copy.deepcopy(order)
    revised["revision"] = int(order.get("revision", 1)) + 1
    scene = revised["scene"]
    if body is not None:
        revised["actors"] = body["actors"]
        revised["pair"] = body["pair"]
    if clip_key:
        scene["clip_key"] = clip_key
    scene["clip_s"] = round(max(0.0, float(clip_s)), 3)
    scene["clip_at_motion_s"] = round(float(now), 3)
    if tempo is not None:
        scene["tempo"] = round(clamp_tempo(tempo), 3)
    if finale is not None:
        name, entry = finale
        scene.setdefault("finales", {})[name] = copy.deepcopy(entry)
    if alt is not None:
        name, value = alt
        for actor in revised.get("actors") or []:
            if actor.get("name") == name:
                actor["alt"] = str(value or "")
    return revised


def revise(holder: str, *, rebuild: bool = False, clip_key: str | None = None,
           tempo: float | None = None, finale: tuple | None = None,
           alt: tuple | None = None) -> dict | None:
    """A revision of the free pair's order that ``holder``'s interaction
    carries: the scene clock is stepped with the scene's clip key (a new
    ``clip_key`` starts it at 0) BEFORE the change and goes on as a fresh
    ``scene.clip_s`` at now; then only the changed fields — ``tempo``,
    ``finale`` ``(name, entry)``, ``alt`` ``(name, alt)``, ``clip_key``, and
    with ``rebuild`` the actors and the pair block anew from the blobs (a
    pose switch in place; the start points and ``held`` stay). Published with
    ``only_current``, stored on every member's blob. Never call it under a
    profile lock. The published order, or None without one."""
    from app.core import motion_orders as mo
    from app.core.motion_orders import publish
    from app.core import pose_scene
    from app.core.interaction_engine import get_interaction, profile_locks
    from app.models.character import get_character_profile, save_character_profile
    inter = get_interaction(holder)
    order = (inter or {}).get("order")
    if not isinstance(order, dict) or not isinstance(order.get("scene"), dict):
        return None
    scene_id = order["scene"]["scene_id"]
    names = mo.actor_names(order)
    try:
        with profile_locks(*names):
            profiles = {name: get_character_profile(name) or {} for name in names}
            current = ((profiles.get(holder) or {}).get("interaction") or {}).get("order")
            if not isinstance(current, dict) or current.get("order_id") != order.get("order_id"):
                return None
            body = None
            if rebuild:
                starts = {a["name"]: a.get("start") for a in current.get("actors") or []}
                held = next((a["name"] for a in current.get("actors") or [] if a.get("held")), "")
                body = _body(profiles[holder]["interaction"], names, profiles, held=held, starts=starts)
            key = clip_key or (body or {}).get("clip_key") or current["scene"].get("clip_key")
            clock = pose_scene._step_clock(scene_id, key)
            revised = _apply(current, now=_now(), clip_s=clock["clip_s"], clip_key=key,
                             tempo=tempo, finale=finale, alt=alt, body=body)
            published = publish(revised, names=names,
                                   locations=[(current.get("target") or {}).get("location_id") or ""],
                                   only_current=current["order_id"])
            for name in names:
                inter_now = profiles[name].get("interaction")
                if isinstance(inter_now, dict) and inter_now.get("id") == inter["id"]:
                    inter_now["order"] = copy.deepcopy(published)
                    if not save_character_profile(name, profiles[name]):
                        logger.warning("pair order %s: revision not stored on %s",
                                       published["order_id"], name)
    except Exception:  # noqa: BLE001 — a revision never costs the scene
        logger.exception("pair order revision of %s failed", scene_id)
        return None
    if tempo is not None:
        pose_scene.set_clock_tempo(scene_id, tempo)
    return published


def _free_holder(scene_id: str) -> str:
    """A member of the free pair whose order plays ``scene_id`` (the index), "" none."""
    from app.core import motion_orders as mo
    for name, order in mo._snapshot():
        if (order.get("kind") == "pair" and order.get("status") != "ended"
                and (order.get("scene") or {}).get("scene_id") == scene_id):
            return name
    return ""


def revise_scene(scene_id: str, *, tempo: float | None = None, finale: tuple | None = None,
                 alt: tuple | None = None, clip_key: str | None = None) -> bool:
    """A revision of the order that plays the scene ``scene_id``: a furniture
    run's (``data.order``, under the run's lock) or a free pair's
    (:func:`revise`). Fresh ``scene.clip_s`` first (decision 3), then only the
    changed fields; published with ``only_current``. Called after every lock.
    False when no order plays that scene."""
    from app.core.motion_orders import publish
    from app.core import pose_scene
    from app.core import prop_action_store as store
    if not isinstance(scene_id, str) or not scene_id:
        return False
    if store.get(scene_id) is not None:
        from app.core import prop_action_engine as engine
        try:
            with engine._lock(scene_id):
                run = store.get(scene_id)
                order = (run or {}).get("data", {}).get("order") if run else None
                if (run is None or run["status"] in store.TERMINAL or not isinstance(order, dict)
                        or not isinstance(order.get("scene"), dict)):
                    return False
                key = clip_key or order["scene"].get("clip_key")
                clock = pose_scene._step_clock(scene_id, key)
                revised = _apply(order, now=_now(), clip_s=clock["clip_s"], clip_key=key,
                                 tempo=tempo, finale=finale, alt=alt)
                run["data"]["order"] = publish(revised, names=store.people(run),
                                                  locations=[run["target"]["location_id"]],
                                                  only_current=order["order_id"])
                engine._save(run)
        except Exception:  # noqa: BLE001 — a revision never costs the run
            logger.exception("scene order revision of run %s failed", scene_id)
            return False
        if tempo is not None:
            pose_scene.set_clock_tempo(scene_id, tempo)
        return True
    holder = _free_holder(scene_id)
    if not holder:
        return False
    return revise(holder, tempo=tempo, finale=finale, alt=alt, clip_key=clip_key) is not None


def _published_tempo(scene_id: str) -> float | None:
    from app.core import prop_action_store as store
    run = store.get(scene_id)
    if run is not None:
        scene = ((run.get("data") or {}).get("order") or {}).get("scene")
    else:
        from app.core import motion_orders as mo
        holder = _free_holder(scene_id)
        scene = ((mo.index_get(holder) or {}).get("scene")) if holder else None
    if not isinstance(scene, dict):
        return None
    try:
        return float(scene.get("tempo"))
    except (TypeError, ValueError):
        return None


def tempo_beat(scene_id: str, tempo: float) -> bool:
    """A beat brought the scene the tempo ``tempo`` (the clock took it
    already): a revision only when it moved ``TEMPO_STEP`` or more from the
    published tempo, or reached a band edge (decision 6); the published
    value is the rounded raw tempo. True when it revised."""
    from app.core import motion_orders as mo
    published = _published_tempo(scene_id)
    if published is None:
        return False
    new = round(float(tempo), 3)
    if not mo.tempo_due(published, new):
        return False
    return revise_scene(scene_id, tempo=new)


# ---------------------------------------------------------------- the end

def end(interaction: dict) -> None:
    """The free pair ``interaction`` (its blob, with ``order``) has ended
    (decision 10): its order — the newest published revision of it — is
    revised to ``status ended`` with ``eta = flip = now`` (published
    ``ORDER_TAIL_S`` more, then the rest placement applies), published with
    ``only_current`` (decision 16): a member that already carries a newer
    order keeps it. Called after every lock."""
    from app.core import motion_orders as mo
    from app.core.motion_orders import publish
    order = (interaction or {}).get("order")
    if not isinstance(order, dict) or not order.get("order_id"):
        return
    names = mo.actor_names(order)
    for name in names:
        newer = mo.index_get(name)
        if (newer and newer.get("order_id") == order["order_id"]
                and int(newer.get("revision", 1)) > int(order.get("revision", 1))):
            order = newer
    if order.get("status") == "ended":
        return
    now = round(_now(), 3)
    ended = copy.deepcopy(order)
    ended.update(status="ended", eta_motion_s=now, flip_motion_s=now,
                 revision=int(order.get("revision", 1)) + 1)
    ended.pop("awaits", None)
    try:
        publish(ended, names=names, locations=[(order.get("target") or {}).get("location_id") or ""],
                   only_current=order["order_id"])
    except Exception:  # noqa: BLE001 — the end is the pair's, the order only follows
        logger.exception("pair order %s: end not published", order.get("order_id"))


# ---------------------------------------------------------------- boot

def _shifted(order: dict, shift: float, alive: float | None) -> dict:
    moved = copy.deepcopy(order)
    moved["revision"] = int(order.get("revision", 1)) + 1
    moved["boot_alive_s"] = alive
    for key in ("issued_motion_s", "eta_motion_s", "flip_motion_s", "deadline_motion_s"):
        if moved.get(key) is not None:
            moved[key] = round(float(moved[key]) + shift, 3)
    if isinstance(moved.get("scene"), dict):
        moved["scene"] = shifted_scene(moved["scene"], shift)
    return moved


def boot(shift: float, alive: float | None) -> None:
    """Server start (``motion_orders.boot``, after the index was rebuilt from
    the runs and the walks): every running free pair back into the index.
    With an order on its blobs: shifted by the downtime ``shift`` (revision
    + 1, marked ``boot_alive_s`` = ``alive``; an order already marked with it
    is filed as it is), its scene clock seeded from it (decision 3). Without
    one (started before E5): its first order once (decision 1, "never
    none") — the next boot finds it on the blobs."""
    from app.core import motion_orders as mo
    from app.core.motion_orders import publish
    from app.core.interaction_engine import (get_interaction, held_participant, members_of,
                                             profile_locks)
    from app.models.character import (get_character_profile, list_available_characters,
                                      save_character_profile)
    seen: set[str] = set()
    for name in list_available_characters():
        try:
            inter = get_interaction(name)
        except Exception:  # noqa: BLE001
            continue
        if not inter or inter.get("execution_kind") == "prop_action" or inter["id"] in seen:
            continue
        seen.add(inter["id"])
        names = list(members_of(inter).values())
        order = inter.get("order")
        if not isinstance(order, dict) or not order.get("order_id"):
            held = held_participant(*names) if len(names) == 2 else ""
            issue_active(inter, names, held=held)
            continue
        if shift > 0 and order.get("boot_alive_s") != alive:
            try:
                with profile_locks(*names):
                    order = publish(_shifted(order, shift, alive), names=names,
                                       locations=[(order.get("target") or {}).get("location_id") or ""])
                    for member in names:
                        profile = get_character_profile(member) or {}
                        blob = profile.get("interaction")
                        if isinstance(blob, dict) and blob.get("id") == inter["id"]:
                            blob["order"] = copy.deepcopy(order)
                            if not save_character_profile(member, profile):
                                logger.warning("pair order %s: shift not stored on %s",
                                               order["order_id"], member)
            except Exception:  # noqa: BLE001
                logger.exception("pair order %s: boot shift failed", order.get("order_id"))
                continue
        else:
            mo.index_put(order, names)
        seed_clock(order)
