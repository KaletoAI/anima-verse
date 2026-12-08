"""The orders of the free pair and the scene revisions of every pose scene
(plan E5 "Paare und Gruppen", Tasks 2 and 6: ``docs/superpowers/plans/
2026-12-08-client-ausfuehrung-e5.md``, decisions 1-3, 5-10, 13-16).

A free pair (``interaction_engine.start_interaction``) is ONE motion order of
kind ``pair`` from its approach to its end (decision 8): an accepted
invitation out of reach starts ``approaching`` (``issue_approach``; the walker
walks on the clients, no journey; ``settle_due`` binds it at its flip and
revises it to ``active``, ``activate``), a pair in reach starts ``active``
(``issue_active``), a pose switch in place, a tempo step, a finale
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
    issue_approach(inv)                          # an accepted yes out of reach
    settle_due()                                 # the travel ticker's beat
    due_in_s()                                   # the ticker's next beat
    arrived(actor, order_id, x, z, yaw, room_id) # POST /play/order/arrived
    pos_report_mode(avatar, x, z)                # POST /play/pos
    cancel_for_actor(name, reason)               # a setter changed an actor
    displaced(prev_orders, order_id)             # motion_orders.publish
    walk_order_of(name)                          # "on the way" (index only)

Checks: ``scripts/smoke_scene_orders.py`` parts 2 and 3.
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
        if (mo.is_free_pair(order) and order.get("status") != "ended"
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
    the runs and the walks): every running free pair back into the index,
    then every approach (:func:`_boot_approaches`).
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
    _boot_approaches(shift, alive)


# ---------------------------------------------------------------- the approach
#
# Plan E5 Task 6 (decisions 5, 7, 9, 13-16): an accepted invitation out of
# reach is ONE pair order with status "approaching" — no journey. The order
# is stored with the invitation (interaction_invites.order_json, as
# {"order": <published>, "arrived": [names]}) and filed in the index for both
# actors; settle_due binds it on its timer.

#: Why an approach fails (English, relayed raw to the HUD; the scene payload
#: translates the answered reason through t(), de.json carries them).
INTERRUPTED = "the approach was interrupted"
MOVED_ON = "the other one moved on"
EXPIRED = "the approach expired"
NOT_SAVED = "the approach could not be saved"

#: The setter reasons that are the held avatar's own movement (its reports
#: through /play/pos): they never end its approach — it moves freely and the
#: frame is laid anew around it at the flip (decisions 7/9).
HELD_FREE_REASONS = frozenset({"position", "room"})


def _record(invite_id: str) -> dict | None:
    """The stored approach of ``invite_id`` ({"order", "arrived"}), or None."""
    import json
    from app.core.db import get_connection
    if not invite_id:
        return None
    try:
        row = get_connection().execute(
            "SELECT order_json FROM interaction_invites WHERE invite_id=?", (invite_id,)).fetchone()
        rec = json.loads(row[0]) if row and row[0] else None
    except Exception:  # noqa: BLE001 — an unreadable record is no approach
        return None
    return rec if isinstance(rec, dict) and isinstance(rec.get("order"), dict) else None


def approach_order(invite_id: str) -> dict | None:
    """The approach order stored with ``invite_id`` (None without one)."""
    return (_record(invite_id) or {}).get("order")


def _store(invite_id: str, order: dict, arrived: list, *, status: str = "approaching") -> bool:
    import json
    from app.core.db import transaction
    with transaction() as conn:
        return conn.execute(
            "UPDATE interaction_invites SET order_json=? WHERE invite_id=? AND status=?",
            (json.dumps({"order": order, "arrived": list(arrived)}), invite_id, status)).rowcount == 1


def walk_order_of(name: str) -> dict | None:
    """The live approaching pair order in which ``name`` has a walk step
    (the index only, no DB read), or None — "on the way" for the gates that
    read only a journey (decision 14a)."""
    from app.core import motion_orders as mo
    return mo._index_pair_approach(name)


def _approach_of_actor(name: str) -> dict | None:
    """The live approaching FREE pair order that names ``name`` (walking or
    standing); a furniture pair's order (kind ``pair``, plan E5 Task 7) is its run's."""
    from app.core import motion_orders as mo
    order = mo.index_get(name) if name else None
    if (mo.is_free_pair(order) and order.get("status") == "approaching"
            and name in mo.actor_names(order)):
        return order
    return None


def _actor_row(order: dict, name: str) -> dict:
    return next((a for a in order.get("actors") or [] if a.get("name") == name), {})


def _walks(actor: dict) -> bool:
    return any(s.get("step") == "walk" for s in actor.get("sequence") or [])


def issue_approach(inv: dict) -> tuple[dict | None, str]:
    """The approach of an accepted invitation ``inv`` (claimed, status
    ``answering``) whose pair failed on the metres alone (``TooFarApart``):
    ``(order, "ok")`` or ``(None, reason)`` — ``no_route``, ``unpassable``,
    the refusal of ``stale_against_pair``, or :data:`NOT_SAVED`.

    The walker is ``walker_of(inv)``, the other one stays. The frame is laid
    around the one who stays (``_held_frame``, decision 7): the walker's
    ``access`` is its first-frame point, the stayer's its position. The
    length of the walk is the walk orders' own (``motion_orders._walk_length``:
    inside a room the visibility path, out in the open the travel route as
    ``hint_route`` — no new server path search); ``eta = flip = estimate(now,
    exit_s, L, speed, 0)``. The walker's sequence is [exit?] walk loop, the
    stayer's [loop]; ``held`` = the stayer is a player's avatar (decision 9),
    ``reports_arrival`` = the walker is one. ``scene`` at ``clip_s`` 0,
    ``pair.id`` the interaction id reserved for the bind (decision 8).

    The walker's live walk ends without a cancel order of its own, and its
    prop run, pair or journey ends as a walk would end it. The order is
    stored in the SAME update that turns the row ``approaching``, published
    after that commit, and stored once more with its seq."""
    import json
    import uuid
    from app.core import motion_orders as mo
    from app.core import travel_engine as travel
    from app.core.animation_clips import clip_loop_count, clip_loops, clip_meta, clip_role_gender
    from app.core.db import transaction
    from app.core.height import height_cm
    from app.core.interaction_engine import (_held_frame, assign_roles, end_interaction,
                                             pair_kind_for_pose, stale_against_pair, walker_of)
    from app.core.keyed_lock import keyed_lock
    from app.core.pose_catalog import group_of
    from app.models.account import is_player_controlled
    from app.models.character import (_interrupt_prop_action, get_character_pos,
                                      get_character_profile, save_character_profile)
    from app.models.world import get_location_by_id
    inviter, invitee, pose = inv["inviter"], inv["invitee"], inv["pose_key"]
    walker = walker_of(inv)
    stayer = inviter if walker == invitee else invitee
    kind = pair_kind_for_pose(pose)
    meta = (clip_meta(kind) or {}) if kind else {}
    if not meta:
        return None, "no_route"
    profiles = {n: get_character_profile(n) or {} for n in (inviter, invitee)}
    who_a, who_b = assign_roles(inviter, invitee, str(profiles[inviter].get("gender") or ""),
                                str(profiles[invitee].get("gender") or ""), clip_role_gender(meta))
    # A traveller stands on its journey's pure point, not on the stored
    # ticker point (plan E6 decision 8, review R2 N3) — start_of below reads
    # the same point.
    from app.core import travel_orders
    pw, ps = get_character_pos(walker), get_character_pos(stayer)
    for _name in (walker, stayer):
        _pure = travel_orders.pure_pos(_name, profile=profiles[_name])
        if _pure is not None:
            if _name == walker:
                pw = {"x": _pure[0], "z": _pure[1]}
            else:
                ps = {"x": _pure[0], "z": _pure[1]}
    if not pw or not ps:
        return None, "no_route"
    frame = _held_frame(stayer, who_a, who_b, meta, {walker: pw, stayer: ps})
    if frame is None:
        return None, "no_route"
    laid, points = frame
    gx, gz = (round(float(v), 3) for v in points[walker])
    stale = stale_against_pair(walker)
    if stale:
        return None, stale
    here = mo.start_of(walker, profile=profiles[walker])
    there = mo.start_of(stayer, profile=profiles[stayer])
    if here is None or there is None:
        return None, "no_route"
    held_pose = str(here.pop("pose_key", "") or "")
    location_id = here.pop("location_id", "") or ""
    there.pop("pose_key", None)
    there.pop("location_id", None)
    location = get_location_by_id(location_id) if location_id else None
    length, hint_route, mode = mo._walk_length(walker, dict(here, location_id=location_id), gx, gz,
                                               here["room_id"], location, location_id, here["y"])
    if length is None:
        return None, mode
    # The exit of the pose held BEFORE anything below lets it go.
    _exit_kind, exit_s = travel.departure_bridge(walker)
    # A walk the walker (or the stayer) is on ends without a cancel order of
    # its own: this order replaces it at once (plan E3 decision 20).
    for name in (walker, stayer):
        mo.cancel_for(name, reason="interaction", quiet=True)
    _interrupt_prop_action(walker, "journey")
    end_interaction(walker, reason="journey")
    # A journey of the walker OR the stayer ends on the point this approach
    # starts from — written now (the stayer is never written below, and the
    # pair anchor counts on it; review R3 B1) — quietly: this order replaces
    # its travel order (E3 decision 20).
    for _name, _at in ((walker, here), (stayer, there)):
        journey = travel.get_journey(_name)
        if journey:
            travel.cancel_journey(_name, journey_id=journey.get("journey_id"), reason="walk",
                                  at=(float(_at["x"]), float(_at["z"])), quiet=True)
    issued = mo._now_s()
    speed = float(travel.get_travel_speed_m_s())
    eta, flip = mo.estimate(issued, exit_s, length, speed, 0.0)
    inter_id = uuid.uuid4().hex[:12]
    yaw = float(laid["yaw"])
    loop = clip_loops(meta)
    roles = {who_a: "a", who_b: "b"}
    walk_seq = []
    if exit_s > 0:
        walk_seq.append(mo.step("exit", group_of(held_pose), held_pose, exit_s))
    walk_seq += [mo.step("walk"), mo.step("loop", group_of(pose), pose)]
    actors = []
    for i, name in enumerate((inviter, invitee)):
        start = here if name == walker else there
        x, z = (gx, gz) if name == walker else (float(ps["x"]), float(ps["z"]))
        actors.append(mo.actor_row(
            name, "actor" if i == 0 else "partner", roles[name], height_cm(profiles[name]), start,
            access=dict(x=x, y=float(start.get("y") or 0.0), z=z, yaw=math.degrees(yaw)),
            sequence=walk_seq if name == walker else [mo.step("loop", group_of(pose), pose)],
            reports_arrival=name == walker and is_player_controlled(walker),
            held=name == stayer and is_player_controlled(stayer)))
    clip_key = clip_key_of({"pose_key": pose, "kind": kind})
    order = mo.new_order(
        "pair", issued_s=issued, eta_s=eta, flip_s=flip, deadline_s=mo.deadline(issued, eta),
        actors=actors, speed_m_s=speed, gait="walk", status="approaching", hint_route=hint_route,
        target=dict(location_id=location_id, room_id=here["room_id"], level=here["level"],
                    floor_y=here["y"], invite_id=inv["invite_id"]),
        scene=mo.scene_block(inter_id, clip_key, 1.0, 0.0, issued),
        pair=mo.pair_block(inter_id, kind, dict(x=laid["x"], z=laid["z"], yaw=yaw, place_id=""),
                           loop, float(meta.get("duration_s") or 0.0),
                           clip_loop_count(meta) if loop else None))
    if profiles[walker].get("place") or exit_s > 0:
        # The walker gets up and goes (issue_walk's seat release): a plain
        # seat without a run is freed nowhere else.
        with keyed_lock("character_profile", walker):
            profile = get_character_profile(walker) or {}
            profile.update(place=None, pose_key="", pose_flavor="")
            if not save_character_profile(walker, profile):
                logger.warning("approach of %s: the seat was not released", walker)
    with transaction() as conn:
        changed = conn.execute(
            "UPDATE interaction_invites SET status='approaching', order_json=? "
            "WHERE invite_id=? AND status='answering'",
            (json.dumps({"order": order, "arrived": []}), inv["invite_id"])).rowcount == 1
    if not changed:
        return None, NOT_SAVED
    published = mo.publish(order, names=[inviter, invitee], locations=[location_id])
    if not _store(inv["invite_id"], published, []):
        logger.info("approach %s: the invitation moved on before its seq was stored", published["order_id"])
    from app.core import sync_topics
    sync_topics.avatars([inviter, invitee], "presence")
    _wake()
    logger.info("Pair approach %s: %s walks %.2f m to %s (%s, flip in %.2f s)", published["order_id"],
                walker, length, stayer, mode, flip - issued)
    return published, "ok"


def _wake() -> None:
    try:
        from app.core import travel_engine as travel
        travel.get_travel_ticker().wake()
    except Exception:  # noqa: BLE001 — no running ticker (scripts, tests)
        pass


def _walked_point(order: dict, actor: dict, now: float) -> tuple[float, float] | None:
    """Where the clients draw ``actor`` of an approach at ``now`` — the
    estimate of ``prop_action_engine._walk_point``: (now - issued - exit)·speed
    metres along its route (``hint_route``, else the straight line from its
    start to its access), at most the whole route."""
    start, access = actor.get("start") or {}, actor.get("access") or {}
    try:
        points = [(float(p[0]), float(p[1])) for p in order.get("hint_route") or []]
        if len(points) < 2:
            points = [(float(start["x"]), float(start["z"])), (float(access["x"]), float(access["z"]))]
        exit_s = sum(float(s.get("nominal_s") or 0.0) for s in actor.get("sequence") or []
                     if s.get("step") == "exit")
        left = max(0.0, (now - float(order["issued_motion_s"]) - exit_s) * float(order.get("speed_m_s") or 0.0))
    except (KeyError, TypeError, ValueError):
        return None
    for a, b in zip(points, points[1:]):
        leg = math.dist(a, b)
        if leg > 0 and left <= leg:
            f = left / leg
            return round(a[0] + (b[0] - a[0]) * f, 3), round(a[1] + (b[1] - a[1]) * f, 3)
        left -= leg
    return points[-1]


def end_approach(order: dict) -> None:
    """The approach ``order`` is over without a pair (decision 10: a free
    pair stands, so no cancel order and no exit pose): an NPC walker is
    first written where the clients draw it (:func:`_walked_point`), then the
    newest revision of the order goes out as the revision ``ended`` (eta =
    flip = now), published with ``only_current`` (decision 16) — a name that
    carries another order by now keeps it. Nothing when the order is no
    longer an approach (bound meanwhile, or ended already). Call it after
    every lock."""
    from app.core import motion_orders as mo
    from app.models.character import set_character_pos
    if not isinstance(order, dict) or not order.get("order_id"):
        return
    names = mo.actor_names(order)
    for name in names:
        newer = mo.index_get(name)
        if (newer and newer.get("order_id") == order["order_id"]
                and int(newer.get("revision", 1)) > int(order.get("revision", 1))):
            order = newer
    if order.get("status") != "approaching":
        return
    now = round(_now(), 3)
    for actor in order.get("actors") or []:
        # Only a walker that still carries this order (no newer one of its own).
        if (_walks(actor) and not actor.get("reports_arrival")
                and (mo.index_get(actor["name"]) or {}).get("order_id") == order["order_id"]):
            point = _walked_point(order, actor, now)
            if point is not None:
                try:
                    set_character_pos(actor["name"], point[0], point[1], preserve_movement_target=True)
                except Exception:  # noqa: BLE001 — the end of the order comes first
                    logger.exception("approach %s: walker %s not written", order["order_id"], actor["name"])
    ended = copy.deepcopy(order)
    ended.update(status="ended", eta_motion_s=now, flip_motion_s=now,
                 revision=int(order.get("revision", 1)) + 1)
    ended.pop("awaits", None)
    try:
        mo.publish(ended, names=names, locations=[(order.get("target") or {}).get("location_id") or ""],
                   only_current=order["order_id"])
    except Exception:  # noqa: BLE001
        logger.exception("approach %s: end not published", order.get("order_id"))


def cancel(inv: dict, reason: str, *, expected_status: str = "approaching") -> bool:
    """Fail the approach ``inv`` with ``reason`` — only when this call owns
    the atomic change ``expected_status`` -> failed (``_fail_invite``, which
    narrates and emits) — and end its order (:func:`end_approach`). True
    when it failed here. Never call it under a lock (the bind's own setters
    find the row ``answering`` and end nothing)."""
    from app.core.interaction_engine import _fail_invite
    from app.core.keyed_lock import _after_locks
    order = approach_order(inv.get("invite_id", ""))
    if not _fail_invite(inv, reason, expected_status=expected_status):
        return False
    if order is not None:
        _after_locks(lambda: end_approach(order))
    return True


def _cancel_order(order: dict, reason: str) -> bool:
    from app.core.interaction_engine import get_invite
    inv = get_invite(str((order.get("target") or {}).get("invite_id") or ""))
    if not inv or inv["status"] != "approaching":
        return False
    if (approach_order(inv["invite_id"]) or {}).get("order_id") != order.get("order_id"):
        return False
    return cancel(inv, reason)


def _quiet_write() -> bool:
    """A position report the approaching avatar writes in its quiet mode
    (decision 15) — the same switch the furniture runs use."""
    import sys
    engine = sys.modules.get("app.core.prop_action_engine")
    return bool(engine is not None and engine._INTERNAL_MUTATION.get())


def cancel_for_actor(name: str, reason: str) -> bool:
    """A setter changed ``name`` (position, room, location, pose, sleep,
    pooled, deleted — ``app.models.character``) or its player clicked
    furniture: an approach ``name`` takes part in is over (decision 14b),
    the invitation fails with :data:`INTERRUPTED`. A no-op for the held
    avatar (it moves freely, the frame is laid anew at the flip) and for a
    write in the quiet mode of the walking avatar. Only the held avatar's
    own movement is exempt (reasons :data:`HELD_FREE_REASONS`): a location
    change, a pose, sleep, pooling or deletion ends its approach as anyone's
    (review Task 6). Index only — the hot
    path of every setter reads no row without an approach. The cancel runs
    after every lock. True when one was found and handed on."""
    order = _approach_of_actor(name)
    if order is None or _quiet_write():
        return False
    if _actor_row(order, name).get("held") and reason in HELD_FREE_REASONS:
        return False
    from app.core.keyed_lock import _after_locks
    logger.info("approach %s: %s interrupted it (%s)", order.get("order_id"), name, reason)
    _after_locks(lambda: _cancel_order(order, INTERRUPTED))
    return True


def displaced(prev_orders: list, order_id: str) -> None:
    """``motion_orders.publish`` filed another order (``order_id``) over a
    live approach of one of its actors (decision 14b): that approach is
    over. Called after every lock (``_after_locks``)."""
    seen = set()
    for prev in prev_orders or []:
        oid = (prev or {}).get("order_id")
        if not oid or oid == order_id or oid in seen:
            continue
        seen.add(oid)
        try:
            _cancel_order(prev, INTERRUPTED)
        except Exception:  # noqa: BLE001 — the new order is published already
            logger.exception("approach %s: displacement not handled", oid)


def walk_invite_of(avatar: str, order_id: str) -> str:
    """The invitation of the approach ``avatar`` walks under ``order_id`` ("" when
    it walks none under that id) — the walking avatar's player gives the
    approach up by walking off (``POST /play/interact/cancel`` with the
    order id: the client never learns the invitation id, decision 8).
    Index only."""
    order = walk_order_of(avatar)
    if order is None or not order_id or order.get("order_id") != order_id:
        return ""
    return str((order.get("target") or {}).get("invite_id") or "")


def pos_report_mode(avatar: str, x: float, z: float) -> str:
    """How ``/play/pos`` treats a report of ``avatar`` while it WALKS an
    approach (decision 15; asked when the furniture mode is ""): "owned" —
    it has reported its arrival, the server holds it on its access; "quiet"
    — still walking and the point lies at the target (inside a building the
    target room's polygon, out in the open the open); "" — no approach it
    walks and reports, or the point lies elsewhere (the write ends the
    approach as any position change does). The held avatar has no walk
    step: its reports are ordinary positions."""
    order = walk_order_of(avatar)
    if order is None or not _actor_row(order, avatar).get("reports_arrival"):
        return ""
    invite_id = str((order.get("target") or {}).get("invite_id") or "")
    if avatar in ((_record(invite_id) or {}).get("arrived") or []):
        return "owned"
    target = order.get("target") or {}
    if target.get("location_id"):
        from app.core import places
        from app.core.furnish_geometry import point_in_poly
        if not target.get("room_id"):
            return ""
        geometry = places._GeometryQuery().room_geometry(target["location_id"], target["room_id"])
        return "quiet" if geometry and point_in_poly((float(x), float(z)), geometry[0]) else ""
    from app.core.world_geometry import location_at_point
    from app.models.world import list_locations
    at = location_at_point(float(x), float(z), list_locations())
    return "" if (at or {}).get("id") else "quiet"


def arrived(actor: str, order_id: str, x: float, z: float, yaw: float, room_id: str) -> dict:
    """The walking avatar reports that it stands at its access (``POST
    /play/order/arrived``, after the furniture runs answered
    ``order_unknown``): ``{"ok": True}`` or a refusal as
    ``prop_action_engine.arrived`` gives — ``order_unknown``, ``arrive_too_far``
    (``ARRIVE_TOL_M`` or more from the access), ``room_mismatch``. A repeated
    report is ok. The arrival is stored with the order (``order_json.arrived``)
    and the ticker woken; the bind waits for the flip."""
    from app.core import motion_orders as mo
    from app.core import places

    def refused(reason):
        return {"ok": False, "status": "refused", "reason": reason}
    try:
        x, z, yaw = float(x), float(z), float(yaw)
        if not (math.isfinite(x) and math.isfinite(z) and math.isfinite(yaw)):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        return refused("invalid_request")
    if not isinstance(actor, str) or not isinstance(order_id, str) or not order_id:
        return refused("order_unknown")
    order = walk_order_of(actor)
    if order is None or order.get("order_id") != order_id:
        return refused("order_unknown")
    invite_id = str((order.get("target") or {}).get("invite_id") or "")
    rec = _record(invite_id)
    if rec is None or rec["order"].get("order_id") != order_id:
        return refused("order_unknown")
    landed = list(rec.get("arrived") or [])
    if actor in landed:
        return {"ok": True}
    access = _actor_row(order, actor).get("access") or {}
    if math.dist((x, z), (float(access.get("x") or 0.0), float(access.get("z") or 0.0))) >= mo.ARRIVE_TOL_M:
        return refused("arrive_too_far")
    target = order.get("target") or {}
    want = (str(target.get("location_id") or ""), str(target.get("room_id") or ""))
    if str(room_id or "") != want[1] or places.where(actor) != want:
        return refused("room_mismatch")
    if not _store(invite_id, rec["order"], landed + [actor]):
        return refused("order_unknown")
    _wake()
    return {"ok": True}


def due_in_s() -> float | None:
    """Motion seconds until the next timed step of an approach — its flip,
    once that has passed (an avatar's report is still out) its deadline —
    None without one: the ticker's next beat (``travel_engine._next_beat_s``)."""
    from app.core import motion_orders as mo
    now = _now()
    times, seen = [], set()
    for _name, order in mo._pair_approaches():
        if order["order_id"] in seen:
            continue
        seen.add(order["order_id"])
        try:
            flip, dl = float(order["flip_motion_s"]), float(order["deadline_motion_s"])
        except (KeyError, TypeError, ValueError):
            continue
        times.append(flip if flip > now else dl)
    return (min(times) - now) if times else None


def _bind(inv: dict, order: dict) -> bool:
    """The flip of a complete approach: the pair starts on the order's plan
    (``start_interaction(..., planned=order)``), the invitation is accepted.
    A refusal of the bind fails the invitation with its reason and ends the
    order. True when it bound."""
    from app.core import interaction_engine as IE
    from app.core.keyed_lock import _after_locks
    if not IE._claim_invite(inv["invite_id"], "approaching"):
        return False
    try:
        inter = IE.start_interaction(inv["inviter"], inv["invitee"], inv["pose_key"],
                                     invite_id=inv["invite_id"], planned=order,
                                     inter_id=str((order.get("pair") or {}).get("id") or ""))
    except ValueError as e:
        logger.info("approach %s of invitation %s ends at the flip: %s", order.get("order_id"),
                    inv["invite_id"], e)
        if IE._fail_invite(inv, str(e)):
            _after_locks(lambda: end_approach(order))
        return False
    except Exception:  # noqa: BLE001 — the next beat tries again
        # A failure after the pair was stored and its active revision
        # published (the steps after the locks) leaves a running pair: that
        # bind counts, the invitation must not go back to "approaching" and
        # fail on the next beat while the pair plays.
        pair_id = str((order.get("pair") or {}).get("id") or "")
        started = IE.get_interaction(inv["inviter"])
        if not (pair_id and started and started.get("id") == pair_id):
            IE._set_invite_status(inv["invite_id"], "approaching")
            logger.exception("approach %s: bind failed", order.get("order_id"))
            return False
        logger.exception("approach %s: bind raised after the pair started — kept", order.get("order_id"))
        inter = started
    if not IE._set_invite_status(inv["invite_id"], "accepted"):
        IE.end_interaction(inv["inviter"], reason="invitation_failed", interaction_id=inter["id"])
        IE._fail_invite(inv, "the accepted answer could not be saved")
        return False
    IE.clear_invites_for(inv["inviter"])
    IE.clear_invites_for(inv["invitee"])
    IE._emit_invite_started(inv, inter)
    return True


def _approach_rows() -> list:
    from app.core.db import get_connection
    try:
        return get_connection().execute(
            "SELECT invite_id, inviter, invitee, pose_key, created_at, status, reason, consent, order_json "
            "FROM interaction_invites WHERE status='approaching'").fetchall()
    except Exception:  # noqa: BLE001
        return []


def settle_due(now_s: float | None = None) -> int:
    """The travel ticker's beat for the free pairs (decision 5): first the
    react pairs whose reaction did not come (``_settle_reactions``); then
    every ``approaching`` invitation with an order — flip reached and every
    actor that reports its arrival (``reports_arrival``) arrived -> bound
    (:func:`_bind`); deadline reached (or the invitation older than
    ``INVITE_MAX_AGE_MIN``) -> failed :data:`EXPIRED` and the order ended;
    last, an approach still in the index whose invitation is no longer
    ``approaching`` (swept, decision 14c) -> its order ended. Returns how
    many pairs it bound."""
    import json
    from app.core import interaction_engine as IE
    from app.core import motion_orders as mo
    IE._settle_reactions()
    now = _now() if now_s is None else float(now_s)
    bound, live = 0, set()
    for row in _approach_rows():
        inv = IE._invite_row(row)
        try:
            rec = json.loads(row[8]) if row[8] else None
            order = rec.get("order") if isinstance(rec, dict) else None
            if not isinstance(order, dict):
                continue                  # an approach of before E5: the boot fails it
            live.add(order.get("order_id"))
            if not IE._fresh(inv["created_at"]):
                cancel(inv, EXPIRED)
                continue
            landed = set(rec.get("arrived") or [])
            reporters = [a["name"] for a in order.get("actors") or [] if a.get("reports_arrival")]
            if float(order["flip_motion_s"]) <= now and all(n in landed for n in reporters):
                if _bind(inv, order):
                    bound += 1
                    continue
                # A bind that failed for another reason is tried again on the
                # next beat — but never past the deadline (review Task 6 I3:
                # without this a bind failing for good retried at the ticker's
                # shortest beat until the invitation's 30-minute age limit).
            if float(order["deadline_motion_s"]) <= now:
                cancel(inv, EXPIRED)
        except Exception:  # noqa: BLE001 — one bad row must not stop the beat
            logger.exception("approach of invitation %s: settle failed", inv.get("invite_id"))
    seen = set()
    for _name, order in mo._pair_approaches():
        oid = order.get("order_id")
        if oid in live or oid in seen:
            continue
        seen.add(oid)
        invite_id = str((order.get("target") or {}).get("invite_id") or "")
        status = (IE.get_invite(invite_id) or {}).get("status")
        if status != "approaching":
            logger.info("approach %s: its invitation is %s — ended", oid, status or "gone")
            end_approach(order)
    return bound


def _boot_approaches(shift: float, alive: float | None) -> None:
    """Boot: every ``approaching`` invitation. With its order: shifted by the
    downtime like a walk (revision + 1, ``boot_alive_s`` = ``alive``; already
    marked with it -> filed as it is) and indexed for both actors. Without
    one (an approach of before E5): failed :data:`INTERRUPTED`, the walker's
    journey cancelled (``e5_migration``; its stored point journey is already
    gone — ``motion_orders.boot`` drops those first)."""
    import json
    from app.core import interaction_engine as IE
    from app.core import motion_orders as mo
    from app.core import travel_engine as travel
    for row in _approach_rows():
        inv = IE._invite_row(row)
        try:
            rec = json.loads(row[8]) if row[8] else None
        except (TypeError, ValueError):
            rec = None
        order = rec.get("order") if isinstance(rec, dict) else None
        if not isinstance(order, dict) or not order.get("order_id"):
            IE._fail_invite(inv, INTERRUPTED, expected_status="approaching")
            walker = IE.walker_of(inv)
            journey = travel.get_journey(walker)
            if journey:
                travel.cancel_journey(walker, journey_id=journey.get("journey_id"), reason="e5_migration",
                                      write_pos=False, quiet=True)
            continue
        names = mo.actor_names(order)
        try:
            if shift > 0 and order.get("boot_alive_s") != alive:
                order = mo.publish(_shifted(order, shift, alive), names=names,
                                   locations=[(order.get("target") or {}).get("location_id") or ""])
                if not _store(inv["invite_id"], order, rec.get("arrived") or []):
                    logger.warning("approach %s: shifted order not stored", order["order_id"])
            else:
                mo.index_put(order, names)
        except Exception:  # noqa: BLE001
            logger.exception("approach %s: boot failed", order.get("order_id"))


def activate(order: dict, interaction: dict, profiles: dict) -> dict:
    """The bind of an approach (inside ``start_interaction(..., planned=)``,
    under both profile locks, decision 8): the SAME order revised to status
    ``active`` — its anchor and every actor's access laid anew from the
    interaction (the frame around the stayer's current position, decision 7),
    ``scene.clip_s`` 0 at now; issued/eta/flip unchanged (a revision starts
    nothing anew). Published with ``only_current`` and stored on the blobs
    the caller saves. Returns the published revision."""
    from app.core import motion_orders as mo
    from app.core import pose_scene
    from app.core.animation_clips import clip_meta
    from app.core.interaction_engine import _role_start
    now = _now()
    anchor = interaction.get("anchor") or {}
    yaw = float(anchor.get("yaw") or 0.0)
    meta = clip_meta(interaction.get("kind") or "") or {}
    members = interaction.get("members") or {}
    role_of = {str(n): role for role, n in members.items()}
    revised = copy.deepcopy(order)
    revised["revision"] = int(order.get("revision", 1)) + 1
    revised["status"] = "active"
    revised.pop("awaits", None)
    loop = bool(interaction.get("loop"))
    revised["pair"] = mo.pair_block(interaction["id"], interaction.get("kind") or "",
                                    dict(x=anchor.get("x") or 0.0, z=anchor.get("z") or 0.0, yaw=yaw,
                                         place_id=anchor.get("place_id") or ""),
                                    loop, float(interaction.get("clip_duration_s") or 0.0),
                                    interaction.get("loop_count") if loop else None)
    for row in revised.get("actors") or []:
        start = _role_start(meta, role_of.get(row.get("name"), ""))
        if start is not None:
            x, z = _role_point(anchor, start, yaw)
            row["access"] = dict(row.get("access") or {}, x=round(x, 3), z=round(z, 3),
                                 yaw=round(math.degrees(yaw), 3))
    clip_key = (revised.get("scene") or {}).get("clip_key") or clip_key_of(interaction)
    pose_scene.restart_clock(interaction["id"], clip_key)
    revised["scene"] = dict(revised.get("scene") or {}, clip_key=clip_key, clip_s=0.0,
                            clip_at_motion_s=round(now, 3))
    names = mo.actor_names(order)
    published = mo.publish(revised, names=names,
                           locations=[(order.get("target") or {}).get("location_id") or ""],
                           only_current=order["order_id"])
    for name in names:
        blob = (profiles.get(name) or {}).get("interaction")
        if isinstance(blob, dict):
            blob["order"] = copy.deepcopy(published)
    return published
