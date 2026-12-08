#!/usr/bin/env python3
"""Scene and pair orders: the order kind ``pair``, the ``scene`` and ``pair``
blocks and the stepped tempo revision (plan E5 Task 1, decisions 2, 6, 11);
part 2: the orders that carry them (plan E5 Task 2, decisions 1, 3, 6, 8, 10, 16).

Usage: ./.venv/bin/python scripts/smoke_scene_orders.py

Part 1 is pure: no world, no server, no model call (the fixture world of
part 2 is initialised first anyway, before any app import). Every expected number below is derived
by hand from the plan, never copied from an output.

[K1] ``new_order("pair", ...)`` without a ``pair`` block raises ValueError, and
     so does one without a ``scene`` block (a pair always plays a scene).
[K2] ``scene_block`` clamps the tempo into the band [0.2, 1]: 1.3 -> 1.0 and
     0.05 -> 0.2; ``clip_s`` -1 -> 0 (a clip clock never runs backwards
     below its start). Numbers are rounded to 3 places: clip_s 12.34567 ->
     12.346, clip_at_motion_s 100.00049 -> 100.0. A finale through
     ``finale_entry`` lands under its name in ``finales`` with the fields
     {id, kind, role, alt, tempo, duration_s, loop_count, started_motion_s}
     (started 101.2346 -> 101.235); a solo finale has role None and alt "".
[K3] The public view of a ``pair`` order (a non-participant, decision 11)
     keeps ``scene`` and ``pair`` and per actor ``clip_role``, ``alt`` and
     ``held``; it drops ``awaits``, the actor's ``role`` and the target
     fields ``execution_id``, ``slot`` and ``invite_id`` (the other target
     fields, here ``location_id``, stay). ``actor_row`` always writes
     ``held`` (default False) and ``alt`` (default "").
[T]  The stepped tempo (decision 6). The provider gives 0.2 + 0.8 * m / 100;
     the measure m starts at 0 and rises by 2 per beat, so the tempo rises by
     0.8 * 2 / 100 = 0.016 per beat: beat k -> 0.2 + 0.016 k (rounded to 3
     places as published). Published at the start: 0.2. A revision is due
     when |new - published| >= TEMPO_STEP = 0.05 (or a band edge is reached).
       beat 1: 0.216, delta 0.016 -> none;  beat 2: 0.232, 0.032 -> none;
       beat 3: 0.248, delta 0.048 < 0.05 -> none;
       beat 4: 0.264, delta 0.064 -> revision, published 0.264;
     the pattern repeats every 4 beats (each delta 4 * 0.016 = 0.064), so
     over 20 beats exactly 5 revisions, at beats 4, 8, 12, 16, 20 (the last
     publishes 0.2 + 0.32 = 0.52). Band edge: published 0.97, new 1.0 ->
     revision although delta 0.03 < 0.05; published 1.0, new 1.0 -> none;
     published 0.23, new 0.2 -> revision (lower edge, delta 0.03).

PART 2 (plan E5 Task 2) runs on the temporary world of
``smoke_prop_action_runs.py`` (its fixtures: a hall of 12 x 10 m, private
clips, the hand-moved motion clock ``F.MOTION``; pose_scene's own
``motion_time`` follows the same clock). No server, no real world DB.

THE FREE PAIR FIXTURE. Ann and Ben in the hall; pose "smoke-hug"
(participants 2, group stand, places 2, finale "hug-climax") plays the pair
clip "hug": duration_s 2.0, loop True, roles a/b with start_xz_m =
anchor_xz_m a = (-0.4, 0), b = (0.4, 0); pose "smoke-hug2" the same shape
with clip "hug2". (The plan names the pose "hug"; the shipped catalog
resolves that text to its own "hugging", so the fixture pose has its own
key — the clip_key is "<pose>|<kind>" either way.)
The plan places Ann at (0; 0) and Ben at (0.8; 0); the hall's corner is the
room edge, so every free-pair point below is the plan's point shifted by
(+2, +5) into the hall: Ann (2; 5), Ben (2.8; 5). No role_gender: the
initiator Ann plays a.

[A1] start_interaction("Ann", "Ben", "smoke-hug") at motion 100.0 -> exactly ONE
     order (both names carry the same order_id), kind pair, status active,
     issued = eta = flip = 100.0. Anchor = the midpoint (2.4; 5), yaw
     atan2(-0, 0.8) = 0. access = anchor + R_y(0)·anchor_xz_m: Ann
     (2.4 - 0.4; 5) = (2; 5), Ben (2.4 + 0.4; 5) = (2.8; 5). scene.clip_key
     "smoke-hug|hug" (pose|kind), clip_s 0, clip_at_motion_s 100.0. pair.id = the
     interaction id on both profiles; both blobs keep the published order
     (interaction.order).
[A2] start_interaction("Ann", "Ben", "smoke-hug2") at 130.0 is a switch in
     place: the SAME order_id, revision 2, clip_key "smoke-hug2|hug2", clip_s 0, clip_at
     130.0, issued_motion_s still 100.0.
[A3] end_interaction("Ann") at 140.0 -> revision 3, status ended, eta = flip
     = 140.0; index_get("Ann") returns it up to 140 + ORDER_TAIL_S 10 =
     150.0 (until is "now > until"), at 150.001 None.
[A4] A new pair at 100.0; at 135.0 Ben gets a walk order (new order_id,
     published by hand — Task 2 has no "displaced" yet). end_interaction("Ann")
     at 140.0 publishes the ended revision with only_current = its order_id
     (decision 16): index_get("Ann") = the ended revision, index_get("Ben")
     = still his walk; the push (sync_topics.order_changed) names both.
[T2] The tempo provider of decision 6, registered here: 0.2 + 0.8·m/100,
     m = 2k at beat k. A setup beat at 100.0 (m = 0) gives 0.2: the clock
     takes 0.2 from 100.0 on, and against the published 1.0 that is a
     revision (band edge). Then 20 beats 5 s apart (motion 100 + 5k): the
     tempo is 0.2 + 0.016k, a revision only every 4 beats (part [T]): beats
     4/8/12/16/20 with tempi 0.264/0.328/0.392/0.456/0.52 — exactly 5. The
     clock takes every beat's value, so before beat k it ran 5 s at each of
     0.2 + 0.016j, j = 0..k-1: clip_s(k) = 5·(0.2k + 0.008·k(k-1))
     = k + 0.04·k(k-1): k=4 -> 4 + 0.48 = 4.48 at 120.0 (= 5·(0.2 + 0.216 +
     0.232 + 0.248)), k=8 -> 8 + 2.24 = 10.24 at 140.0, k=12 -> 12 + 5.28
     = 17.28, k=16 -> 16 + 9.6 = 25.6, k=20 -> 20 + 15.2 = 35.2 at 200.0;
     each revision's clip_at_motion_s is its beat's motion.
[T3] No provider: a pair issued at 100.0 whose clock runs at 0.2 from 100.0
     on; revise_scene(scene, tempo=1.0) at 200.0 -> the revision carries
     clip_s 0.2·100 = 20.0, clip_at 200.0, tempo 1.0; a client taking it
     over at 210.0 computes 20 + 10·1 = 30.0 (without the fresh clip_s it
     would be 0 + 110·1 = 110).
[T4] A pair issued at 124.0 (tempo 1): at 130.0 its clock stands at 6.0;
     revise("Ann", clip_key="smoke-hug2|hug2") restarts it (_step_clock with
     the new clip): _clocks clip_s 0, clip "smoke-hug2|hug2"; the revision clip_s 0,
     clip_at 130.0.
[F1] begin_finale(scene, "Ann", tempo=0.5) at 200.0, finale clip "hug-climax"
     2.0 s, loop_count 1 (no sidecar count -> 1 cycle) -> a revision with
     scene.finales.Ann = {id, kind "hug-climax", role "a", alt "", tempo 0.5,
     duration_s 2.0·1/0.5 = 4.0, loop_count 1, started_motion_s 200.0}; a
     second begin_finale while it shows -> "finale_playing", no revision.
[P1] A furniture pair (``authored_pair``: pose run-pair, clip run-pair,
     roles a/b): the published order (kind still prop_action) carries
     pair.id = run.data.interaction_id = profile interaction id after
     _activate; scene.scene_id = the execution_id, clip_key
     "run-pair|run-pair"; the active revision has clip_s 0 and clip_at = the
     motion second the run went active.
[P2] A solo furniture run (ability pose, pose sitting): scene present, no
     pair block; clip_key "sitting|solo" (the held pose, "<pose>|solo").
[P3] A combined run (phases prepare -> drink, 5 game s each; drink holds a
     second solo pose Q): the phase change publishes a revision whose actors
     each end with a sequence step "phase" (pose Q), clip_key "Q|solo",
     clip_s 0, clip_at = the motion second of the change; issued_motion_s
     unchanged.
[P4] Decision 10 for furniture: the pair of [P1] (members a, b) ends with a
     standing up and b kept seated (``_finish(run, "completed", "ended",
     keep_seated=b)`` — the path a follow pose takes for b) at motion T.
     The run's order (revision n, the active one) gets ONE revision n + 1,
     status ended, eta_motion_s = flip_motion_s = T, the same order_id;
     a gets a cancel order (kind cancel, another order_id, status ended)
     naming a alone. A solo furniture run (ability pose) cancelled at T:
     only retire — the run's order keeps its revision and its status
     active, and no ended revision of it is published (index_get of the
     actor = its cancel; no index entry carries an ended revision of it).
[S1b] In [P4] the cancel of a is published BEFORE the ended revision
     (its seq is lower), and the ended revision goes out with only_current
     (decision 16): index_get(a) = a's cancel, index_get(b) = the ended
     revision of the run's order — which still names a among its actors
     (the client keeps it off a, whose own row carries the cancel).
[B1] A running free pair WITHOUT an order (written by hand, as before E5):
     motion_orders.boot() -> exactly one live pair order (status active) in
     the index for both, stored on both blobs; a second boot against the same
     motion_alive_s gives the same order_id (no second order).
[B2] A running free pair WITH an order: scene.clip_s 4.0 @ clip_at 50.0,
     tempo 0.5, finales.Ann.started_motion_s 51.0, motion_alive_s 53.0; boot
     at 113.0 (shift 113 - 53 = 60.0) -> clip_at 110.0, finale 111.0,
     revision + 1, boot_alive_s 53.0; _clocks[scene] = 4.0 + (113 - 110)·0.5
     = 4.0 + 3.0·0.5 = 5.5 at motion 113.0 (= the clock at shutdown,
     4.0 + (53 - 50)·0.5); a client at 113.0 computes the same 5.5.
[B3] The same for an active solo furniture run (T = its activation second):
     clip_s 4.0 @ T, tempo 0.5, finale started T + 1, alive T + 3, boot at
     T + 63 -> clip_at T + 60, finale T + 61, _clocks = 5.5.
"""
from __future__ import annotations

import json
import os
import sys
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import smoke_prop_action_runs as RUNS  # noqa: E402  (its fixture world: paths.init first)

F = RUNS.F
F.paths.init(F.ROOT / "world")

from app.core import motion_orders as mo  # noqa: E402

FAILURES: list[str] = []


def check(ok: bool, label: str) -> None:
    print(("  ok   " if ok else "  FAIL ") + label)
    if not ok:
        FAILURES.append(label)


def raises(label: str, fn) -> None:
    try:
        fn()
    except ValueError:
        check(True, f"{label} raises ValueError")
        return
    check(False, f"{label} raises ValueError")


def _actor(name: str, clip_role: str, *, alt: str = "", held: bool = False) -> dict:
    return mo.actor_row(name, "partner", clip_role, 170,
                        {"x": 1, "y": 0, "z": 2, "yaw": 0, "room_id": "", "level": 0},
                        access={"x": 1.5, "y": 0, "z": 2, "yaw": 90},
                        sequence=[mo.step("walk"), mo.step("loop", "pair", "hug")],
                        alt=alt, held=held)


def _blocks() -> tuple[dict, dict]:
    scene = mo.scene_block("int-1", "pair:hug:a", 0.6, 3.0, 100.0)
    pair = mo.pair_block("int-1", "hug", {"x": 2.0, "z": 3.0, "yaw": 45.0, "place_id": ""},
                         True, 4.0, None)
    return scene, pair


def _common(**over) -> dict:
    base = dict(issued_s=100.0, eta_s=104.0, flip_s=104.0, deadline_s=114.0,
                actors=[_actor("Ann", "a", alt="b"), _actor("Ben", "b", held=True)],
                target={"location_id": "", "execution_id": "x-1", "slot": "s-1",
                        "invite_id": "inv-1"},
                speed_m_s=1.4, gait="walk", status="approaching")
    base.update(over)
    return base


def part_k1() -> None:
    print("\n[K1] pair needs its pair and scene blocks")
    scene, pair = _blocks()
    raises("pair without pair block", lambda: mo.new_order("pair", scene=scene, **_common()))
    raises("pair without scene block", lambda: mo.new_order("pair", pair=pair, **_common()))
    order = mo.new_order("pair", scene=scene, pair=pair, **_common())
    check(order["kind"] == "pair" and order["scene"] == scene and order["pair"] == pair,
          "pair with both blocks: kind pair, the blocks on top")
    check("pair" in mo.KINDS and mo.KINDS == ("prop_action", "walk", "pair", "cancel"),
          f"KINDS = prop_action, walk, pair, cancel (got {mo.KINDS})")


def part_k2() -> None:
    print("\n[K2] scene_block clamps and rounds")
    hi = mo.scene_block("s", "k", 1.3, -1.0, 100.00049)
    check(hi["tempo"] == 1.0, f"tempo 1.3 -> 1.0, got {hi['tempo']}")
    check(hi["clip_s"] == 0.0, f"clip_s -1 -> 0, got {hi['clip_s']}")
    check(hi["clip_at_motion_s"] == 100.0, f"clip_at 100.00049 -> 100.0, got {hi['clip_at_motion_s']}")
    lo = mo.scene_block("s", "k", 0.05, 12.34567, 0.0)
    check(lo["tempo"] == 0.2, f"tempo 0.05 -> 0.2, got {lo['tempo']}")
    check(lo["clip_s"] == 12.346, f"clip_s 12.34567 -> 12.346, got {lo['clip_s']}")
    check(set(lo) == {"scene_id", "clip_key", "tempo", "clip_s", "clip_at_motion_s", "finales"}
          and lo["finales"] == {}, f"scene block keys, no finales -> {{}} (got {sorted(lo)})")
    fin = mo.finale_entry("fin-1", "pair", role="a", alt="", tempo=0.5, duration_s=2.4,
                          loop_count=2, started_s=101.2346)
    with_f = mo.scene_block("s", "k", 0.5, 1.0, 100.0, finales={"Ann": fin})
    got = with_f["finales"].get("Ann") or {}
    check(set(got) == {"id", "kind", "role", "alt", "tempo", "duration_s", "loop_count",
                       "started_motion_s"}, f"finale keys (got {sorted(got)})")
    check((got.get("id"), got.get("role"), got.get("loop_count"), got.get("started_motion_s"))
          == ("fin-1", "a", 2, 101.235), f"finale values (got {got})")
    solo = mo.finale_entry("fin-2", "solo")
    check(solo["role"] is None and solo["alt"] == "", f"solo finale: role None, alt '' (got {solo})")


def part_k3() -> None:
    print("\n[K3] the public view of a pair order")
    plain = mo.actor_row("Cid", "solo", "", 170, {"x": 0, "y": 0, "z": 0, "yaw": 0})
    check(plain.get("held") is False and plain.get("alt") == "",
          f"actor_row defaults held False, alt '' (got {plain.get('held')!r}, {plain.get('alt')!r})")
    scene, pair = _blocks()
    order = mo.new_order("pair", scene=scene, pair=pair, awaits="reaction",
                         **_common(status="waiting"))
    view = mo._public_view(order)
    check(view.get("scene") == scene and view.get("pair") == pair, "scene and pair are public")
    check("awaits" not in view, "no awaits")
    for key in ("execution_id", "slot", "invite_id"):
        check(key not in view["target"], f"no target.{key}")
    check(view["target"].get("location_id") == "", "target.location_id stays")
    ann, ben = view["actors"]
    check((ann.get("clip_role"), ann.get("alt"), ann.get("held")) == ("a", "b", False),
          f"Ann: clip_role a, alt b, held False (got {ann})")
    check((ben.get("clip_role"), ben.get("alt"), ben.get("held")) == ("b", "", True),
          f"Ben: clip_role b, alt '', held True (got {ben})")
    check("role" not in ann, "no actor role")


def part_t() -> None:
    print("\n[T] the stepped tempo")
    check(mo.TEMPO_STEP == 0.05, f"TEMPO_STEP 0.05 (got {mo.TEMPO_STEP})")
    published = 0.2
    revisions = []
    for beat in range(1, 21):
        new = round(0.2 + 0.8 * (2 * beat) / 100, 3)
        if mo.tempo_due(published, new):
            revisions.append(beat)
            published = new
        if beat == 3:
            check(not mo.tempo_due(0.2, new), f"beat 3: 0.248 vs 0.2, delta 0.048 -> none (new {new})")
    check(revisions == [4, 8, 12, 16, 20], f"revisions at beats 4, 8, 12, 16, 20 (got {revisions})")
    check(published == 0.52, f"last published 0.52 (got {published})")
    check(mo.tempo_due(0.97, 1.0), "0.97 -> 1.0: band edge, revision")
    check(not mo.tempo_due(1.0, 1.0), "1.0 -> 1.0: none")
    check(mo.tempo_due(0.23, 0.2), "0.23 -> 0.2: lower band edge, revision")


# ---------------------------------------------------------------- part 2

from app.core import animation_clips as clips  # noqa: E402
from app.core import hooks, pose_catalog  # noqa: E402
from app.core import interaction_engine as IE  # noqa: E402
from app.core import pose_scene as PS  # noqa: E402
from app.core import prop_action_engine as A  # noqa: E402
from app.core import prop_action_store as R  # noqa: E402
from app.core import sync_topics  # noqa: E402

C = F.C
OWNER = "smoke.scene_orders"
# pose_scene imported motion_time by name: it follows the fixture's clock too.
PS.motion_time = lambda: F.MOTION[0]


def at(seconds: float) -> None:
    """The motion clock (orders, runs and pose_scene) stands at ``seconds``."""
    F.MOTION[0] = float(seconds)


def _pair_clip(kind: str, duration: float, loop: bool) -> None:
    directory = F.ROOT / "clips"
    directory.mkdir(exist_ok=True)
    for role in ("a", "b"):
        (directory / f"{kind}__{role}.fbx").write_bytes(b"private scene-order fixture")
    (directory / f"{kind}.json").write_text(json.dumps(dict(
        kind=kind, pair=True, duration_s=duration, loop=loop, roles=["a", "b"],
        geometry=dict(roles=dict(a=dict(start_xz_m=[-.4, 0], anchor_xz_m=[-.4, 0]),
                                 b=dict(start_xz_m=[.4, 0], anchor_xz_m=[.4, 0]))))))


def free_world() -> str:
    """A fresh fixture world with Ann (2; 5) and Ben (2.8; 5) in the hall."""
    for run in R.live_runs():
        A.cancel(run["actor"], run["execution_id"])
    _name, target, _pid = RUNS.setup_run()
    _pair_clip("hug", 2.0, True)
    _pair_clip("hug2", 2.0, True)
    _pair_clip("hug-climax", 2.0, False)
    clips._clear_entries_cache()
    entries = pose_catalog.world_entries("pose")
    for key, kind, finale in (("smoke-hug", "hug", "hug-climax"), ("smoke-hug2", "hug2", "")):
        entries[key] = dict(participants=2, animation=kind, group="stand", places=2, yaw_offset=0,
                            prompt="Two people holding each other")
        if finale:
            entries[key]["finale_animation"] = finale
    pose_catalog.replace_world_entries("pose", entries)
    pose_catalog.reload_catalogs()
    loc = target["location_id"]
    for who, x in (("Ann", 2.0), ("Ben", 2.8)):
        assert C.save_character_profile(who, {"character_name": who, "template": "npc-temporary"},
                                        create_new=True)
        C.save_character_current_location(who, loc)
        C.save_character_current_room(who, "hall")
        C.set_character_pos(who, x, 5.0)
    PS._clocks.clear()
    hooks.unregister_owned_providers(OWNER)
    return loc


def order_of(name: str) -> dict:
    return mo.index_get(name) or {}


def actor(order: dict, name: str) -> dict:
    return next((a for a in order.get("actors") or [] if a.get("name") == name), {})


def near(a, b, tol=1e-6) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) <= tol


def start_pair(t: float, pose: str = "smoke-hug") -> dict:
    at(t)
    return IE.start_interaction("Ann", "Ben", pose)


def part_a() -> None:
    print("\n[A1] a free pair in reach gets one active pair order")
    free_world()
    inter = start_pair(100.0)
    ann, ben = order_of("Ann"), order_of("Ben")
    check(bool(ann) and ann.get("order_id") == ben.get("order_id"),
          f"one order for both (got {ann.get('order_id')}, {ben.get('order_id')})")
    check((ann.get("kind"), ann.get("status")) == ("pair", "active"), f"kind pair, active (got {ann.get('kind')}, {ann.get('status')})")
    check(all(near(ann.get(k), 100.0) for k in ("issued_motion_s", "eta_motion_s", "flip_motion_s")),
          f"issued = eta = flip = 100.0 (got {[ann.get(k) for k in ('issued_motion_s', 'eta_motion_s', 'flip_motion_s')]})")
    anchor = (ann.get("pair") or {}).get("anchor") or {}
    check(near(anchor.get("x"), 2.4) and near(anchor.get("z"), 5.0) and near(anchor.get("yaw"), 0.0),
          f"anchor (2.4; 5) yaw 0 (got {anchor})")
    pa, pb = actor(ann, "Ann").get("access") or {}, actor(ann, "Ben").get("access") or {}
    check(near(pa.get("x"), 2.0) and near(pa.get("z"), 5.0), f"access Ann (2; 5) (got {pa})")
    check(near(pb.get("x"), 2.8) and near(pb.get("z"), 5.0), f"access Ben (2.8; 5) (got {pb})")
    check((actor(ann, "Ann").get("clip_role"), actor(ann, "Ben").get("clip_role")) == ("a", "b"),
          "clip roles Ann a, Ben b")
    scene = ann.get("scene") or {}
    check((scene.get("clip_key"), scene.get("clip_s"), scene.get("clip_at_motion_s"))
          == ("smoke-hug|hug", 0.0, 100.0), f"scene smoke-hug|hug, clip_s 0 @ 100.0 (got {scene})")
    ids = {(C.get_character_profile(n).get("interaction") or {}).get("id") for n in ("Ann", "Ben")}
    check(ids == {inter["id"]} and (ann.get("pair") or {}).get("id") == inter["id"]
          and scene.get("scene_id") == inter["id"], f"pair.id = scene_id = interaction id (got {ids}, {ann.get('pair')})")
    stored = [((C.get_character_profile(n).get("interaction") or {}).get("order") or {}).get("order_id")
              for n in ("Ann", "Ben")]
    check(bool(ann.get("order_id")) and stored == [ann.get("order_id")] * 2, f"both blobs keep the order (got {stored})")

    print("\n[A2] a pose switch in place is a revision")
    start_pair(130.0, "smoke-hug2")
    two = order_of("Ann")
    check(two.get("order_id") == ann.get("order_id") and two.get("revision") == 2,
          f"same order_id, revision 2 (got {two.get('order_id')}, {two.get('revision')})")
    s2 = two.get("scene") or {}
    check((s2.get("clip_key"), s2.get("clip_s"), s2.get("clip_at_motion_s")) == ("smoke-hug2|hug2", 0.0, 130.0),
          f"clip_key smoke-hug2|hug2, clip_s 0 @ 130.0 (got {s2})")
    check(near(two.get("issued_motion_s"), 100.0), f"issued still 100.0 (got {two.get('issued_motion_s')})")
    check(((C.get_character_profile("Ben").get("interaction") or {}).get("order") or {}).get("revision") == 2,
          "Ben's blob carries revision 2")

    print("\n[A3] the end is a revision 'ended'")
    at(140.0)
    IE.end_interaction("Ann")
    three = order_of("Ann")
    check((three.get("order_id"), three.get("revision"), three.get("status"))
          == (ann.get("order_id"), 3, "ended"), f"revision 3, ended (got {three.get('revision')}, {three.get('status')})")
    check(near(three.get("eta_motion_s"), 140.0) and near(three.get("flip_motion_s"), 140.0),
          f"eta = flip = 140.0 (got {three.get('eta_motion_s')}, {three.get('flip_motion_s')})")
    at(150.0)
    check(mo.index_get("Ann") is not None, "still published at 150.0")
    at(150.001)
    check(three.get("status") == "ended" and mo.index_get("Ann") is None, "gone at 150.001")

    print("\n[A4] the end revision takes back no index entry")
    free_world()
    start_pair(100.0)
    pair_id = order_of("Ann").get("order_id")
    at(135.0)
    start = {"x": 2.8, "y": 0.0, "z": 5.0, "yaw": None, "room_id": "hall", "level": 0}
    walk = mo.new_order("walk", issued_s=135.0, eta_s=137.0, flip_s=137.0,
                        deadline_s=mo.deadline(135.0, 137.0),
                        actors=[mo.actor_row("Ben", "walker", "", 170, start)],
                        target={"location_id": C.get_character_current_location("Ben"),
                                "room_id": "hall", "x": 4.0, "z": 5.0},
                        speed_m_s=1.4, gait="walk", status="approaching")
    walk = mo.publish(walk, names=["Ben"], locations=[""])
    pushes = []
    real = sync_topics.order_changed
    with patch.object(sync_topics, "order_changed", lambda who, where: (pushes.append(list(who)), real(who, where))):
        at(140.0)
        IE.end_interaction("Ann")
    a4, b4 = order_of("Ann"), order_of("Ben")
    check((a4.get("order_id"), a4.get("status")) == (pair_id, "ended"), f"Ann: the ended pair revision (got {a4.get('order_id')}, {a4.get('status')})")
    check(b4.get("order_id") == walk["order_id"], f"Ben: still his walk (got {b4.get('order_id')} {b4.get('kind')})")
    check(any({"Ann", "Ben"} <= set(p) for p in pushes), f"the push names both (got {pushes})")


def _provider(state: dict):
    def tempo(**_kw):
        return 0.2 + 0.8 * state["m"] / 100
    hooks.unregister_owned_providers(OWNER)
    hooks.register_provider("scene.tempo", tempo, owner=OWNER)


def _beat(sid: str) -> None:
    PS.emit_active(scene_id=sid, kind="interaction", members=["Ann", "Ben"],
                   roles={"a": "Ann", "b": "Ben"}, pose_key="smoke-hug", delta_game_s=1.0)


def part_t2() -> None:
    print("\n[T2] the tempo is a stepped revision with a fresh clip_s")
    free_world()
    sid = start_pair(100.0)["id"]
    state = {"m": 0}
    _provider(state)
    _beat(sid)
    setup = order_of("Ann")
    check((setup.get("revision"), (setup.get("scene") or {}).get("tempo")) == (2, 0.2),
          f"setup beat: revision 2, tempo 0.2 (got {setup.get('revision')}, {(setup.get('scene') or {}).get('tempo')})")
    seen = []
    last = setup.get("revision")
    for k in range(1, 21):
        at(100.0 + 5 * k)
        state["m"] = 2 * k
        _beat(sid)
        now = order_of("Ann")
        if now.get("revision") != last:
            last = now.get("revision")
            sc = now.get("scene") or {}
            seen.append((k, sc.get("tempo"), sc.get("clip_s"), sc.get("clip_at_motion_s")))
    want = [(4, 0.264, 4.48, 120.0), (8, 0.328, 10.24, 140.0), (12, 0.392, 17.28, 160.0),
            (16, 0.456, 25.6, 180.0), (20, 0.52, 35.2, 200.0)]
    check(len(seen) == 5, f"exactly 5 revisions in 20 beats (got {len(seen)})")
    check(seen == want, f"beats/tempi/clip_s/clip_at {want} (got {seen})")
    hooks.unregister_owned_providers(OWNER)
    IE.end_interaction("Ann")


def part_t3_t4() -> None:
    from app.core import pair_orders as PO
    print("\n[T3] a tempo revision without a provider carries a fresh clip_s")
    free_world()
    sid = start_pair(100.0)["id"]
    PS._clocks[sid]["tempo"] = 0.2
    at(200.0)
    check(PO.revise_scene(sid, tempo=1.0) is True, "revise_scene answers True")
    o = order_of("Ann")
    sc = o.get("scene") or {}
    check((sc.get("clip_s"), sc.get("clip_at_motion_s"), sc.get("tempo")) == (20.0, 200.0, 1.0),
          f"clip_s 20.0 @ 200.0, tempo 1.0 (got {sc})")
    client = sc.get("clip_s", 0) + (210.0 - sc.get("clip_at_motion_s", 0)) * sc.get("tempo", 0)
    check(near(client, 30.0), f"a client at 210.0 computes 30.0 (got {client})")
    IE.end_interaction("Ann")

    print("\n[T4] a new clip_key restarts the server clock without a row reader")
    free_world()
    sid = start_pair(124.0)["id"]
    at(130.0)
    check(near(PS._step_clock(sid)["clip_s"], 6.0), "the clock stands at 6.0")
    PO.revise("Ann", clip_key="smoke-hug2|hug2")
    clock = PS._clocks.get(sid) or {}
    check(near(clock.get("clip_s"), 0.0) and clock.get("clip") == "smoke-hug2|hug2",
          f"_clocks restarted at 0 on smoke-hug2|hug2 (got {clock})")
    sc = order_of("Ann").get("scene") or {}
    check((sc.get("clip_key"), sc.get("clip_s"), sc.get("clip_at_motion_s")) == ("smoke-hug2|hug2", 0.0, 130.0),
          f"revision clip_s 0 @ 130.0 (got {sc})")
    IE.end_interaction("Ann")


def part_f1() -> None:
    print("\n[F1] a finale is a revision")
    free_world()
    sid = start_pair(200.0)["id"]
    before = order_of("Ann").get("revision")
    got = PS.begin_finale(sid, "Ann", tempo=0.5)
    check(got.get("ok") is True, f"begin_finale ok (got {got})")
    o = order_of("Ann")
    fin = ((o.get("scene") or {}).get("finales") or {}).get("Ann") or {}
    check(o.get("revision") == before + 1, f"one revision (got {o.get('revision')} after {before})")
    check(bool(fin.get("id")) and (fin.get("kind"), fin.get("role"), fin.get("alt"), fin.get("tempo"),
                                   fin.get("duration_s"), fin.get("loop_count"), fin.get("started_motion_s"))
          == ("hug-climax", "a", "", 0.5, 4.0, 1, 200.0), f"finales.Ann (got {fin})")
    again = PS.begin_finale(sid, "Ann", tempo=0.5)
    check(again.get("reason") == "finale_playing" and order_of("Ann").get("revision") == before + 1,
          f"second finale: finale_playing, no revision (got {again})")
    PS.end_finales(sid)
    IE.end_interaction("Ann")


def _active_run(ability="pose", pair=False):
    """A furniture run brought to active; (run, motion second it went active)."""
    for run in R.live_runs():
        A.cancel(run["actor"], run["execution_id"])
    PS._clocks.clear()
    if pair:
        name, partner, target, _pid = RUNS.authored_pair()
        eid = RUNS.request(name, target, members=[partner])["execution_id"]
        A.respond(partner, eid, True)
    else:
        name, target, _pid = RUNS.setup_run(ability)
        eid = RUNS.request(name, target)["execution_id"]
    went = None
    for step in (30, 2, 2, 2, 2):
        RUNS.tick(step)
        if R.get(eid)["status"] == "active":
            went = F.MOTION[0]
            break
    return R.get(eid), went


def part_p() -> None:
    print("\n[P1] a furniture pair carries the pair and scene blocks")
    run, went = _active_run(pair=True)
    check(run["status"] == "active", f"the pair run is active (got {run['status']})")
    order = run["data"].get("order") or {}
    eid = run["execution_id"]
    a, b = R.people(run)
    inter = C.get_character_profile(a).get("interaction") or {}
    check(order.get("kind") == "prop_action", f"kind still prop_action (got {order.get('kind')})")
    check(bool(run["data"].get("interaction_id"))
          and (order.get("pair") or {}).get("id") == run["data"].get("interaction_id") == inter.get("id"),
          f"pair.id = run interaction_id = profile id (got {(order.get('pair') or {}).get('id')}, "
          f"{run['data'].get('interaction_id')}, {inter.get('id')})")
    sc = order.get("scene") or {}
    check((sc.get("scene_id"), sc.get("clip_key")) == (eid, "run-pair|run-pair"),
          f"scene_id = execution_id, clip_key run-pair|run-pair (got {sc.get('scene_id')}, {sc.get('clip_key')})")
    check((order.get("status"), sc.get("clip_s")) == ("active", 0.0) and near(sc.get("clip_at_motion_s"), went),
          f"active revision clip_s 0 @ {went} (got {order.get('status')}, {sc})")
    check(order_of(a).get("revision") == order.get("revision"), "the index holds that revision")
    A.cancel(a, eid)

    print("\n[P2] a solo furniture run carries a scene, no pair")
    run, _went = _active_run()
    order = run["data"].get("order") or {}
    check("pair" not in order and (order.get("scene") or {}).get("clip_key") == f"{A._held_pose(run)}|solo"
          and A._held_pose(run) == "sitting", f"scene sitting|solo, no pair (got {order.get('scene')}, {order.get('pair')})")
    A.cancel(run["actor"], run["execution_id"])

    print("\n[P3] a phase change is a revision with a phase step and a new clip_key")
    from app.core.pose_catalog import get_catalog
    second = next(k for k, e in sorted(get_catalog("pose").items())
                  if k != "sitting" and e.get("participants", 1) == 1 and e.get("group") == "seat")
    for r_ in R.live_runs():
        A.cancel(r_["actor"], r_["execution_id"])
    name, target, pid = RUNS.setup_run("combined")
    doc = F.props.read_sidecar(pid)
    doc["actions"][0]["phases"][1]["pose_key"] = second
    F.props._write_sidecar(pid, doc)
    target["definition_revision"] = F.props.get_prop(pid)["revision"]
    eid = RUNS.request(name, target)["execution_id"]
    for step in (30, 2, 2):
        RUNS.tick(step)
        if R.get(eid)["status"] == "active":
            break
    first = R.get(eid)["data"]["order"]
    RUNS.tick(5)
    run = R.get(eid)
    order = run["data"].get("order") or {}
    sc = order.get("scene") or {}
    check(run["phase"] == "drink" and order.get("phase") == "drink", f"phase drink (got {run['phase']}, {order.get('phase')})")
    steps = [((a_.get("sequence") or [{}])[-1].get("step"), (a_.get("sequence") or [{}])[-1].get("pose_key"))
             for a_ in order.get("actors") or []]
    check(steps and all(s == ("phase", second) for s in steps), f"each actor ends with phase {second} (got {steps})")
    check((sc.get("clip_key"), sc.get("clip_s")) == (f"{second}|solo", 0.0) and near(sc.get("clip_at_motion_s"), F.MOTION[0]),
          f"clip_key {second}|solo, clip_s 0 @ {F.MOTION[0]} (got {sc})")
    check(order.get("issued_motion_s") == first.get("issued_motion_s") and order.get("revision") == first.get("revision") + 1,
          f"issued unchanged, revision + 1 (got {order.get('issued_motion_s')}, {order.get('revision')})")
    A.cancel(name, eid)


def part_p4() -> None:
    print("\n[P4] the end of a furniture pair with a member kept seated is a revision 'ended'")
    run, _went = _active_run(pair=True)
    eid = run["execution_id"]
    a, b = R.people(run)
    before = dict(run["data"].get("order") or {})
    check(before.get("status") == "active" and before.get("pair"), f"the pair order is active (got {before.get('status')})")
    at(F.MOTION[0] + 3.0)
    end_s = F.MOTION[0]
    with A._internal_mutation():
        A._finish(R.get(eid), "completed", "ended", keep_seated=b)
    oa, ob = order_of(a), order_of(b)
    check((ob.get("order_id"), ob.get("revision"), ob.get("status")) == (before.get("order_id"), before.get("revision") + 1, "ended"),
          f"b carries revision n + 1 = {before.get('revision') + 1}, ended (got {ob.get('order_id')}, {ob.get('revision')}, {ob.get('status')})")
    check(near(ob.get("eta_motion_s"), end_s) and near(ob.get("flip_motion_s"), end_s),
          f"eta = flip = {end_s} (got {ob.get('eta_motion_s')}, {ob.get('flip_motion_s')})")
    check(oa.get("kind") == "cancel" and oa.get("order_id") != before.get("order_id")
          and [x.get("name") for x in oa.get("actors") or []] == [a],
          f"a: a cancel order for a alone (got {oa.get('kind')}, {oa.get('order_id')}, {[x.get('name') for x in oa.get('actors') or []]})")
    print("\n[S1b] the cancel goes out first, the ended revision takes back no index entry")
    check(oa.get("seq", 0) < ob.get("seq", 0), f"cancel seq {oa.get('seq')} < ended seq {ob.get('seq')}")
    # The ended revision still names a: a client must not let it reach a through b's row (a keeps its cancel).
    check(a in [x.get("name") for x in ob.get("actors") or []],
          f"the ended revision still names a (got {[x.get('name') for x in ob.get('actors') or []]})")
    for r_ in R.live_runs():
        A.cancel(r_["actor"], r_["execution_id"])

    print("\n[P4] a solo furniture run ends by retire only")
    run, _went = _active_run()
    eid, name = run["execution_id"], run["actor"]
    before = dict(run["data"].get("order") or {})
    at(F.MOTION[0] + 3.0)
    A.cancel(name, eid)
    mine = order_of(name)
    stored = R.get(eid)["data"].get("order") or {}
    check(mine.get("kind") == "cancel" and mine.get("order_id") != before.get("order_id"),
          f"the actor carries its cancel (got {mine.get('kind')}, {mine.get('order_id')})")
    check((stored.get("revision"), stored.get("status")) == (before.get("revision"), "active"),
          f"the solo order keeps revision {before.get('revision')} and status active (got {stored.get('revision')}, {stored.get('status')})")
    ended_solo = [n for n, o in mo._snapshot() if o.get("order_id") == before.get("order_id") and o.get("status") == "ended"]
    check(not ended_solo, f"no index entry carries an ended revision of the solo order (got {ended_solo})")


def _bare_pair(inter_id: str) -> None:
    """A running free pair as it was stored before E5: no order on the blobs."""
    started = F.game_time().canonical()
    for name, role in (("Ann", "a"), ("Ben", "b")):
        profile = C.get_character_profile(name)
        profile["interaction"] = dict(id=inter_id, kind="hug", role=role, members={"a": "Ann", "b": "Ben"},
                                      pose_key="smoke-hug", anchor={"x": 2.4, "z": 5.0, "yaw": 0.0, "place_id": None},
                                      started_at_game=started, clip_duration_s=2.0, loop=True, loop_count=None)
        assert C.save_character_profile(name, profile)


def part_b() -> None:
    print("\n[B1] boot migrates a running free pair without an order")
    free_world()
    at(300.0)
    _bare_pair("boot-b1")
    mo.boot()
    ann, ben = order_of("Ann"), order_of("Ben")
    check(ann.get("kind") == "pair" and ann.get("status") == "active" and ann.get("order_id") == ben.get("order_id"),
          f"one active pair order for both (got {ann.get('kind')}, {ann.get('status')})")
    live = {o.get("order_id") for _n, o in mo._snapshot() if o.get("kind") == "pair"}
    check(len(live) == 1, f"exactly one pair order (got {live})")
    blob = (C.get_character_profile("Ben").get("interaction") or {}).get("order") or {}
    check(bool(blob.get("order_id")) and blob.get("order_id") == ann.get("order_id"), "stored on the blobs")
    mo.boot()
    again = {o.get("order_id") for _n, o in mo._snapshot() if o.get("kind") == "pair"}
    check(len(again) == 1 and again == live, f"a second boot: the same order (got {again})")
    IE.end_interaction("Ann")

    print("\n[B2] boot shifts a free scene and seeds its clock")
    free_world()
    sid = start_pair(50.0)["id"]
    for name in ("Ann", "Ben"):
        profile = C.get_character_profile(name)
        order = profile["interaction"]["order"]
        order["scene"].update(clip_s=4.0, clip_at_motion_s=50.0, tempo=0.5, finales={
            "Ann": mo.finale_entry("fin-b2", "hug-climax", role="a", tempo=0.5, duration_s=4.0,
                                   loop_count=1, started_s=51.0)})
        assert C.save_character_profile(name, profile)
    rev = order_of("Ann").get("revision")
    mo._write_alive(53.0)
    at(113.0)
    PS._clocks.clear()
    mo.boot()
    o = order_of("Ann")
    sc = o.get("scene") or {}
    fin = (sc.get("finales") or {}).get("Ann") or {}
    check(near(sc.get("clip_at_motion_s"), 110.0) and near(fin.get("started_motion_s"), 111.0),
          f"clip_at 110.0, finale 111.0 (got {sc.get('clip_at_motion_s')}, {fin.get('started_motion_s')})")
    check(o.get("revision") == rev + 1 and o.get("boot_alive_s") == 53.0,
          f"revision + 1, boot_alive_s 53.0 (got {o.get('revision')}, {o.get('boot_alive_s')})")
    clock = PS._clocks.get(sid) or {}
    check(near(clock.get("clip_s"), 5.5) and near(clock.get("motion"), 113.0) and near(clock.get("tempo"), 0.5)
          and clock.get("clip") == "smoke-hug|hug", f"_clocks 5.5 @ 113.0, tempo 0.5 (got {clock})")
    client = sc.get("clip_s", 0) + (113.0 - sc.get("clip_at_motion_s", 0)) * sc.get("tempo", 0)
    check(near(client, 5.5), f"a client at 113.0 computes 5.5 (got {client})")
    blob = (C.get_character_profile("Ben").get("interaction") or {}).get("order") or {}
    check(blob.get("revision") == o.get("revision"), "the blobs keep the shifted order")
    IE.end_interaction("Ann")

    print("\n[B3] boot shifts an active furniture scene and seeds its clock")
    run, went = _active_run()
    eid = run["execution_id"]
    t = round(went, 3)
    with A._lock(eid):
        run = R.get(eid)
        run["data"]["order"]["scene"].update(clip_s=4.0, clip_at_motion_s=t, tempo=0.5, finales={
            run["actor"]: mo.finale_entry("fin-b3", "solo-climax", tempo=0.5, duration_s=4.0,
                                          loop_count=1, started_s=t + 1)})
        A._save(run)
    mo._write_alive(t + 3)
    at(t + 63)
    PS._clocks.clear()
    mo.boot()
    order = R.get(eid)["data"]["order"]
    sc = order.get("scene") or {}
    fin = (sc.get("finales") or {}).get(run["actor"]) or {}
    check(near(sc.get("clip_at_motion_s"), t + 60) and near(fin.get("started_motion_s"), t + 61),
          f"clip_at T+60, finale T+61 (got {sc.get('clip_at_motion_s')} / {fin.get('started_motion_s')}, T {t})")
    clock = PS._clocks.get(eid) or {}
    check(near(clock.get("clip_s"), 5.5), f"_clocks 5.5 (got {clock})")
    A.cancel(run["actor"], eid)


def main() -> int:
    for part in (part_k1, part_k2, part_k3, part_t, part_a, part_t2, part_t3_t4, part_f1, part_p, part_p4, part_b):
        try:
            part()
        except Exception as exc:  # noqa: BLE001
            check(False, f"{part.__name__} raised {type(exc).__name__}: {exc}")
    if FAILURES:
        print(f"\nFAILED: {len(FAILURES)} check(s)")
        return 1
    print("\nall scene-order checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
