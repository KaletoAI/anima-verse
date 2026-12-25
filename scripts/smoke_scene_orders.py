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
     {id, kind, role, alt, tempo, duration_s, loop_count, started_motion_s, effects}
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
     roles a/b): the published order (kind pair since plan E5 Task 7) carries
     pair.id = run.data.interaction_id = profile interaction id after
     _activate; scene.scene_id = the execution_id, clip_key
     "run-pair|run-pair"; the active revision has clip_s 0 and clip_at = the
     motion second the run went active.
[P1b] The same furniture pair still APPROACHING (requested, the partner
     said yes, not ticked): its order is kind pair, status approaching — and
     it is NOT a free pair's approach (plan E5 Task 7: the free-pair index
     reads look for a pair order WITHOUT a furniture run, target.execution_id
     ""): motion_orders.walking is False for both members (a furniture
     approach is neither a walk order nor a free approach — as before Task 7),
     _pair_approaches() is empty, pair_orders.walk_order_of None for both,
     pair_orders.due_in_s() None (no free approach is timed),
     pair_orders.cancel_for_actor(member, "position") False, and
     pair_orders.settle_due() leaves the run approaching with its order at
     the same order_id and revision (it does not end it as an approach whose
     invitation is gone).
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
[B4] An active furniture PAIR run from before E5 (its stored order written
     back by hand as it was then: kind prop_action, no scene, no pair; no
     run.data.interaction_id; both blobs carry the interaction id
     "pre-e5-pair"), booted without downtime (motion_alive_s = now, shift 0):
     its order is published anew from the run, once — the same order_id,
     revision + 1, kind pair, status active, scene.scene_id = execution_id,
     clip_key "run-pair|run-pair", clip_s 0 @ the boot second (the clock
     restarts: the old order carried none), pair.id = "pre-e5-pair" (the
     members' interaction id, which the contact code groups by) =
     run.data.interaction_id; the index holds that revision for both; the
     scene clock is seeded at 0 under "run-pair|run-pair". A second boot
     leaves the revision as it is (the order has its scene now).
[B5] The same for an active SOLO furniture run from before E5: kind stays
     prop_action, scene present (clip_key "sitting|solo"), no pair block,
     revision + 1.
PART 3 (plan E5 Task 6, decisions 5, 7, 9, 13, 14, 15, 16): the free pair's
APPROACH is a pair order, bound on its timer (``pair_orders.settle_due``),
no journey. Same fixture world and pose "smoke-hug" (start_xz_m = anchor_xz_m
a = (-0.4, 0), b = (0.4, 0)). ``travel._bake_route`` is patched to the straight
line (no server path search is judged here), speed 1.5 m/s
(``travel.DEFAULT_SPEED_M_S``), START_SLACK_S 0.5, entry 0 (a free pair has no
entry clip: flip = eta), exit 0 (standing NPCs). The plan's points lie in the
open; the fixture's hall location covers (-2..17, -2..12), so every open point
below is the plan's point shifted by (+100, +50): plan (x; z) -> (100 + x;
50 + z). Published numbers are rounded to 3 places.

[N1] Ann (100; 50) invites Ben (106; 50), both NPCs; Ben says yes
     (resolve_invite) at motion 0: 6 m > MAX_START_DISTANCE_M 4.5 ->
     TooFarApart -> status "approaching", NO journey (get_journey of both
     None). Walker = Ben (walker_of: the one who said yes). Roles: no
     role_gender, the inviter Ann plays a, Ben b. The frame is laid around
     Ann (the one who stays): yaw = atan2(-(50 - 50), 106 - 100) = 0; Ann's
     first frame is her own point, so the anchor = Ann - R(0)·(-0.4, 0) =
     (100.4; 50); Ben's access = anchor + R(0)·(0.4, 0) = (100.8; 50); Ann's
     access = her position (100; 50). L = 106 - 100.8 = 5.2 (the straight
     route); eta = 0 + 5.2 / 1.5 + 0.5 = 3.4666667 + 0.5 = 3.9666667 -> 3.967;
     flip = eta = 3.967; deadline = 3.9666667 + max(10, 0.5·3.9666667 =
     1.983) = 13.9666667 -> 13.967. Ben's sequence [walk, loop], Ann's
     [loop]; neither is held, neither reports its arrival (NPCs); scene
     clip_s 0 at clip_at 0.0, clip_key "smoke-hug|hug"; pair.id is a reserved
     interaction id; the order is stored in interaction_invites.order_json;
     walking("Ben") True, walking("Ann") False (Ann has no walk step).
[N2] Motion 3.9 < 3.967: settle_due binds nothing (still "approaching").
     Motion 3.9671 >= 3.967: bound — profile["interaction"]["id"] of both =
     pair.id, Ben written onto his role point anchor + R(0)·anchor_xz_m b =
     (100.8; 50), the index carries revision 2 of the SAME order_id, status
     active, issued 0.0 and eta 3.967 unchanged (a revision starts nothing
     anew), scene clip_s 0 at clip_at 3.967 (the motion second of the bind,
     3.9671 rounded); the invitation "accepted"; the hook
     interaction.invite_started exactly once.
[N3] As N1; at 2.0 Ann is moved to plan (10; 0) = (110; 50) by a write
     that does not pass the setters' interruption (cancel_for_actor patched
     out — what is tested is the bind's own check, the last line of defence
     for a held avatar, H3): 10 m from her planned point (100; 50) > 4.5 ->
     at 3.9671 the invitation "failed" with reason "the other one moved on",
     the order ended, no interaction.
[N4] As N1; cancel_invite at 2.0 -> status "cancelled"; the order ends as
     the REVISION "ended" (decision 10: a free pair stands, no exit pose, so
     no cancel order): same order_id, revision 2, eta = flip = 2.0, for both
     names. Before it the server writes the walker where the clients draw
     him (the estimate of prop_action_engine._walk_point): walked = (2.0 - 0
     - exit 0)·1.5 = 3.0 m from (106; 50) towards (100.8; 50), so Ben at
     (106 - 3.0; 50) = (103.0; 50). settle_due at 5.0 binds nothing.
[N5] As N1; clear_invites_for("Ann") at 2.0 -> "stale", the order ends as in
     N4, settle_due at 5.0 binds nothing.
[S1] As N1; Ann (the one who stands, an NPC) is given a stroll walk at 2.0
     (issue_walk): the invitation "failed" ("the approach was interrupted"),
     the pair order's revision "ended" reaches Ben only (decision 16), Ann's
     index entry stays her walk; at 3.9671 nothing binds. The same with the
     walk published by hand (no setter at all: only motion_orders.publish's
     displacement sees it): the same result, and pair_orders.cancel runs with
     no lock held (neither _INDEX_LOCK nor a profile lock).
[N6] As N1; the bind raises a RuntimeError every time (start_interaction
     patched): at the flip 3.9671 the invitation stays "approaching", the
     next timed step due_in_s() is the deadline 13.967 - 3.9671 = 9.9999 s
     (not a negative number that pins the ticker to its shortest beat); at
     13.9671 the failing bind is tried once more and the deadline fails the
     invitation "the approach expired", the order ended.
[N7] As N1; start_interaction binds the pair and THEN raises (a step after
     its locks): settle_due at 3.9671 counts the bind (1), the invitation is
     "accepted" and the interaction id is pair.id — it is not set back to
     "approaching" to fail on the next beat while the pair plays.
[S4] As N1; set_character_pos("Ann", ...) at 2.0 -> aborted as in S1.
[K2] As N1; the world is frozen (the motion clock stands at 2.0), the
     invitation row is swept (_sweep_invites, created_at older than 24 h) ->
     the next settle_due publishes the order as "ended", walking("Ben") False.
[S2] As N1 in the hall of the fixture (plan points shifted by (+2, +8):
     Ann (2; 8), Ben (8; 8); the device's box ends at z 5.5): the same
     numbers (the visibility path in the empty strip is the straight line,
     L 5.2). At 2.0 walking("Ben") True -> a furniture request of Ben is
     refused "journey_already_active", npc_actions.candidates() leaves Ben
     out; the approach goes on (still "approaching").
[S3] As V in the hall: Ben (the walking avatar) asks for the furniture
     action at 2.0 -> his own click wins (cancel_for_actor before the gates):
     the invitation "failed" ("the approach was interrupted"), the run
     admitted (status approaching). Before it, a click the server refuses
     for its own definition (an unknown action id) leaves the approach
     alone (still "approaching").
[S6] An NPC outside the pair on a room-change walk (adjacent -> hall) asks
     for a furniture action: _validate(..., offer=True) "" and the request
     admitted (the run replaces the walk silently, plan E3 decision 20).
[H1] Ann is an avatar (held), Ben an NPC: Ben's access (100.8; 50) as in
     N1; Ann's row held true, reports_arrival false for both.
[H2] Ann reports (1.0; 0) = (101; 50) at 2.0 (an ordinary write, no abort):
     at the flip the frame is laid anew around (101; 50) with the order's
     yaw 0: anchor = (101 + 0.4; 50) = (101.4; 50), Ben bound on (101.4 +
     0.4; 50) = (101.8; 50), Ann not moved; the active revision carries that
     anchor and Ben's access (101.8; 50).
[H3] Ann at (5.0; 0) = (105; 50) at 2.0: 5 m from her planned point > 4.5
     -> "failed" "the other one moved on" at the flip.
[H4] As H1: the held avatar's own movement (setter reasons "position",
     "room") ends nothing; her falling asleep (reason "sleep") does — the
     invitation "failed" "the approach was interrupted", the order ended.
[V]  Two avatars: walker Ben reports_arrival true; Ann held true,
     reports_arrival false. /play/pos (decision 15): Ben at (3; 0) = (103;
     50) at 2.0 -> pos_report_mode "quiet", the position written, the
     invitation still "approaching", the index keeps the pair order (same
     order_id, no cancel order); Ann's report -> "" without an abort. At the
     flip without Ben's report nothing binds; check_can_pair of Ben with a
     third at 2.0 says "Ben is travelling". pair_orders.arrived("Ben",
     order_id, ...) at (1.4; 0) = (101.4; 50): 0.6 m from (100.8; 50) >= 0.5
     -> arrive_too_far; at (0.9; 0) = (100.9; 50): 0.1 < 0.5 -> ok; then
     pos_report_mode "owned" and the route answers server_owned with the
     position unchanged; the next settle_due binds (the bind's own
     check_can_pair does not call Ben travelling). Without a report until
     the deadline 13.967: "failed" "the approach expired".
[V2] As V: the walking avatar Ben walks off at 2.0 — his client posts
     /play/interact/cancel with {"order_id"}: an id he walks under none -> 404;
     the pair order's id -> ok, the invitation "cancelled", the order ended.
[B]  Restart: an approach issued at 0, motion_alive_s 3.0, boot at 63.0 ->
     shift 60.0: issued 60.0, eta 3.967 + 60 = 63.967, scene clip_at 0.0 ->
     60.0, revision + 1, boot_alive_s 3.0, order_json holds the shifted
     order; a second boot against the same stamp shifts nothing.
[M]  Migration: an "approaching" invitation WITHOUT order_json (before E5)
     and a stored point journey of Ben (written straight into his profile —
     nothing starts one any more) -> after the boot the invitation "failed"
     ("the approach was interrupted"), Ben's journey gone.
[M2] A profile still carrying a stored POINT journey (before E5: target "",
     target_point (103; 50), journey_id "old-point"), no invitation -> after
     motion_orders.boot the profile holds no "journey" key, movement_target
     "", and travel_engine logs "Journey cancelled: Ben (e5_migration)" —
     the boot recognises the journey by its empty target alone.
"""
from __future__ import annotations

import json
import logging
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
                speed_m_s=1.5, gait="walk", status="approaching")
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
    # Plan E6 Task 1 added the travel kind behind the four of E5.
    check("pair" in mo.KINDS and mo.KINDS == ("prop_action", "walk", "pair", "cancel", "travel"),
          f"KINDS = prop_action, walk, pair, cancel, travel (got {mo.KINDS})")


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
                       "started_motion_s", "effects"} and got.get("effects") == [],
          f"finale keys (got {sorted(got)})")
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


#: The furniture target of the last fixture world (part 3 asks for it).
LAST_TARGET: list = [None]


def free_world() -> str:
    """A fresh fixture world with Ann (2; 5) and Ben (2.8; 5) in the hall."""
    for run in R.live_runs():
        A.cancel(run["actor"], run["execution_id"])
    _name, target, _pid = RUNS.setup_run()
    LAST_TARGET[0] = target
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
                        speed_m_s=1.5, gait="walk", status="approaching")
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
    check(order.get("kind") == "pair", f"kind pair (got {order.get('kind')})")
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
    target["definition_revision"] = F.props.get_prop(pid)["action_revision"]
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


def part_p1b() -> None:
    from app.core import pair_orders
    print("\n[P1b] a furniture pair approach is a pair order, not a free pair's approach")
    for run in R.live_runs():
        A.cancel(run["actor"], run["execution_id"])
    name, partner, target, _pid = RUNS.authored_pair()
    eid = RUNS.request(name, target, members=[partner])["execution_id"]
    A.respond(partner, eid, True)
    run = R.get(eid)
    order = run["data"].get("order") or {}
    check((run["status"], order.get("kind"), order.get("status")) == ("approaching", "pair", "approaching"),
          f"approaching run, order kind pair status approaching (got {run['status']}, {order.get('kind')}, "
          f"{order.get('status')})")
    members = R.people(run)
    check(not any(mo.walking(n) for n in members), f"walking False for {members}")
    check(mo._pair_approaches() == [], f"no free approach in the index (got {mo._pair_approaches()})")
    check(all(pair_orders.walk_order_of(n) is None for n in members), "walk_order_of None for both")
    check(pair_orders.due_in_s() is None, f"due_in_s None (got {pair_orders.due_in_s()})")
    check(all(pair_orders.cancel_for_actor(n, "position") is False for n in members),
          "cancel_for_actor False for both")
    pair_orders.settle_due()
    after = R.get(eid)
    kept = (after["data"].get("order") or {})
    check((after["status"], kept.get("order_id"), kept.get("revision"), kept.get("status"))
          == ("approaching", order.get("order_id"), order.get("revision"), "approaching"),
          f"settle_due leaves the run and its order alone (got {after['status']}, {kept.get('revision')}, "
          f"{kept.get('status')})")
    check(all((order_of(n) or {}).get("order_id") == order.get("order_id") for n in members),
          "the index still files the run's order for both")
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

    print("\n[B4] boot republishes an active furniture pair from before E5 with its scene")
    run, _went = _active_run(pair=True)
    eid = run["execution_id"]
    rev, oid = _pre_e5(eid, "pre-e5-pair")
    names = R.people(R.get(eid))
    mo._write_alive(F.MOTION[0])
    PS._clocks.clear()
    mo.boot()
    run = R.get(eid)
    order = run["data"].get("order") or {}
    sc = order.get("scene") or {}
    check((order.get("order_id"), order.get("revision"), order.get("kind"), order.get("status"))
          == (oid, rev + 1, "pair", "active"),
          f"same order_id, revision + 1, kind pair, active (got {order.get('order_id') == oid}, "
          f"{order.get('revision')} vs {rev}, {order.get('kind')}, {order.get('status')})")
    check((sc.get("scene_id"), sc.get("clip_key"), sc.get("clip_s")) == (eid, "run-pair|run-pair", 0.0)
          and near(sc.get("clip_at_motion_s"), F.MOTION[0]), f"scene run-pair|run-pair 0 @ boot (got {sc})")
    check((order.get("pair") or {}).get("id") == "pre-e5-pair" == run["data"].get("interaction_id"),
          f"pair.id = the blobs' interaction id (got {(order.get('pair') or {}).get('id')}, "
          f"{run['data'].get('interaction_id')})")
    check(all(order_of(n).get("revision") == rev + 1 and order_of(n).get("order_id") == oid for n in names),
          "the index holds the new revision for both")
    clock = PS._clocks.get(eid) or {}
    check(clock.get("clip") == "run-pair|run-pair" and near(clock.get("clip_s"), 0.0), f"clock seeded at 0 (got {clock})")
    mo.boot()
    check(R.get(eid)["data"]["order"].get("revision") == rev + 1, "a second boot republishes nothing")
    A.cancel(names[0], eid)

    print("\n[B5] boot republishes an active solo furniture run from before E5 with its scene")
    run, _went = _active_run()
    eid = run["execution_id"]
    rev, oid = _pre_e5(eid, "")
    mo._write_alive(F.MOTION[0])
    mo.boot()
    order = R.get(eid)["data"].get("order") or {}
    check((order.get("order_id"), order.get("revision"), order.get("kind")) == (oid, rev + 1, "prop_action")
          and (order.get("scene") or {}).get("clip_key") == "sitting|solo" and "pair" not in order,
          f"prop_action, scene sitting|solo, no pair, revision + 1 (got {order.get('kind')}, "
          f"{order.get('revision')} vs {rev}, {order.get('scene')}, {order.get('pair')})")
    A.cancel(run["actor"], eid)


def _pre_e5(eid: str, inter_id: str) -> tuple[int, str]:
    """Write a live run's stored order back to its form before E5 (kind
    prop_action, no scene, no pair, no run.data.interaction_id); a pair's
    blobs get the interaction id ``inter_id``. Returns (revision, order_id)."""
    with A._lock(eid):
        run = R.get(eid)
        order = run["data"]["order"]
        order["kind"] = "prop_action"
        order.pop("scene", None)
        order.pop("pair", None)
        run["data"].pop("interaction_id", None)
        A._save(run)
        if inter_id:
            for name in R.people(run):
                profile = C.get_character_profile(name)
                profile["interaction"]["id"] = inter_id
                assert C.save_character_profile(name, profile)
        return order["revision"], order["order_id"]


# ---------------------------------------------------------------- part 3

from app.core import travel_engine as T  # noqa: E402
from app.core.db import get_connection, transaction  # noqa: E402

#: Where the plan's (0; 0) lies: in the open (part 3), or in the hall's free strip.
OPEN = (100.0, 50.0)
HALL = (2.0, 8.0)


def _straight(start, goal, here, character_name=None, start_room=""):
    """The travel route as the straight line (part 3 judges no path search)."""
    return [[float(start[0]), float(start[1])], [float(goal[0]), float(goal[1])]], float(T.get_travel_speed_m_s())


def pt(x: float, z: float = 0.0, origin=OPEN) -> tuple[float, float]:
    return origin[0] + x, origin[1] + z


def approach_world(*, origin=OPEN) -> None:
    """Fresh fixture world; Ann on the plan's (0; 0), Ben on (6; 0); no order, no invitation."""
    free_world()
    with mo._INDEX_LOCK:
        mo._INDEX.clear()
    with transaction() as conn:
        conn.execute("DELETE FROM interaction_invites")
    for who, dx in (("Ann", 0.0), ("Ben", 6.0)):
        C.set_character_pos(who, *pt(dx, 0.0, origin))
    at(0.0)


def accept(t: float = 0.0) -> tuple[str, dict]:
    at(t)
    iid = IE.create_invite("Ann", "Ben", "smoke-hug")
    return iid, IE.resolve_invite(iid, True)


def invite_status(iid: str) -> tuple:
    row = IE.get_invite(iid) or {}
    return row.get("status"), row.get("reason")


def stored(iid: str) -> dict:
    row = get_connection().execute("SELECT order_json FROM interaction_invites WHERE invite_id=?",
                                   (iid,)).fetchone()
    return json.loads(row[0]) if row and row[0] else {}


def pos_of(name: str) -> tuple[float, float]:
    p = C.get_character_pos(name) or {}
    return p.get("x"), p.get("z")


def at_point(name: str, x: float, z: float, tol: float = 1e-3) -> bool:
    px, pz = pos_of(name)
    return near(px, x, tol) and near(pz, z, tol)


def steps(order: dict, name: str) -> list:
    return [s.get("step") for s in actor(order, name).get("sequence") or []]


class _Emits:
    """Counts one hook while the real emit runs."""

    def __init__(self, event: str):
        self.event, self.count = event, 0

    def __enter__(self):
        real = hooks.emit

        def spy(event, *a, **k):
            if event == self.event:
                self.count += 1
            return real(event, *a, **k)
        self._patch = patch.object(hooks, "emit", spy)
        self._patch.start()
        return self

    def __exit__(self, *exc):
        self._patch.stop()


def _avatars(*names):
    return patch("app.models.account.is_player_controlled", side_effect=lambda n: n in names)


def part_n() -> None:
    from app.core import pair_orders as PO
    with patch.object(T, "_bake_route", _straight):
        print("\n[N1] an accepted invitation out of reach is a pair order, not a journey")
        approach_world()
        iid, res = accept(0.0)
        check(res.get("status") == "approaching", f"status approaching (got {res})")
        check(invite_status(iid)[0] == "approaching", f"the row is approaching (got {invite_status(iid)})")
        check(T.get_journey("Ben") is None and T.get_journey("Ann") is None, "no journey for either")
        check(IE.walker_of(IE.get_invite(iid)) == "Ben", "the walker is Ben (he said yes)")
        o = order_of("Ben")
        check((o.get("kind"), o.get("status")) == ("pair", "approaching")
              and order_of("Ann").get("order_id") == o.get("order_id"),
              f"one pair order, approaching, for both (got {o.get('kind')}, {o.get('status')})")
        anchor = (o.get("pair") or {}).get("anchor") or {}
        check(near(anchor.get("x"), 100.4) and near(anchor.get("z"), 50.0) and near(anchor.get("yaw"), 0.0),
              f"anchor (100.4; 50) yaw 0 (got {anchor})")
        ab, aa = actor(o, "Ben").get("access") or {}, actor(o, "Ann").get("access") or {}
        check(near(ab.get("x"), 100.8) and near(ab.get("z"), 50.0), f"Ben's access (100.8; 50) (got {ab})")
        check(near(aa.get("x"), 100.0) and near(aa.get("z"), 50.0), f"Ann's access = her position (got {aa})")
        check((actor(o, "Ann").get("clip_role"), actor(o, "Ben").get("clip_role")) == ("a", "b"), "roles Ann a, Ben b")
        check(steps(o, "Ben") == ["walk", "loop"] and steps(o, "Ann") == ["loop"],
              f"sequences Ben [walk, loop], Ann [loop] (got {steps(o, 'Ben')}, {steps(o, 'Ann')})")
        check(not any(actor(o, n).get("held") or actor(o, n).get("reports_arrival") for n in ("Ann", "Ben")),
              "neither held nor reporting (two NPCs)")
        times = [o.get(k) for k in ("issued_motion_s", "eta_motion_s", "flip_motion_s", "deadline_motion_s")]
        check(times == [0.0, 3.967, 3.967, 13.967], f"issued 0, eta = flip 3.967, deadline 13.967 (got {times})")
        sc = o.get("scene") or {}
        check((sc.get("clip_key"), sc.get("clip_s"), sc.get("clip_at_motion_s")) == ("smoke-hug|hug", 0.0, 0.0),
              f"scene smoke-hug|hug, clip_s 0 @ 0.0 (got {sc})")
        pair_id = (o.get("pair") or {}).get("id")
        check(bool(pair_id) and sc.get("scene_id") == pair_id, f"pair.id reserved, = scene_id (got {pair_id})")
        check((o.get("target") or {}).get("invite_id") == iid, "target.invite_id names the invitation")
        check((stored(iid).get("order") or {}).get("order_id") == o.get("order_id"), "order_json holds the order")
        check(mo.walking("Ben") and not mo.walking("Ann"), "walking: Ben yes, Ann no")

        print("\n[N2] the timer binds at the flip")
        at(3.9)
        PO.settle_due()
        check(invite_status(iid)[0] == "approaching" and IE.get_interaction("Ben") is None,
              f"3.9 < 3.967: nothing bound (got {invite_status(iid)})")
        at(3.9671)
        with _Emits("interaction.invite_started") as emits:
            bound = PO.settle_due()
        check(bound == 1, f"one bound (got {bound})")
        ids = {(C.get_character_profile(n).get("interaction") or {}).get("id") for n in ("Ann", "Ben")}
        check(ids == {pair_id}, f"the interaction id is pair.id (got {ids})")
        check(at_point("Ben", 100.8, 50.0) and at_point("Ann", 100.0, 50.0),
              f"Ben on (100.8; 50), Ann on (100; 50) (got {pos_of('Ben')}, {pos_of('Ann')})")
        two = order_of("Ben")
        check((two.get("order_id"), two.get("revision"), two.get("status")) == (o.get("order_id"), 2, "active"),
              f"revision 2 of the same order, active (got {two.get('order_id')}, {two.get('revision')}, {two.get('status')})")
        check((two.get("issued_motion_s"), two.get("eta_motion_s")) == (0.0, 3.967), "issued and eta unchanged")
        sc2 = two.get("scene") or {}
        check((sc2.get("clip_s"), sc2.get("clip_at_motion_s")) == (0.0, 3.967), f"scene clip_s 0 @ 3.967 (got {sc2})")
        check(invite_status(iid)[0] == "accepted", f"accepted (got {invite_status(iid)})")
        check(emits.count == 1, f"interaction.invite_started once (got {emits.count})")
        IE.end_interaction("Ann")

        print("\n[N3] the one who stays moved on: the bind fails")
        approach_world()
        iid, _res = accept(0.0)
        at(2.0)
        with patch.object(PO, "cancel_for_actor", lambda *a, **k: False):
            C.set_character_pos("Ann", *pt(10.0))
        at(3.9671)
        PO.settle_due()
        check(invite_status(iid) == ("failed", PO.MOVED_ON), f"failed, the other one moved on (got {invite_status(iid)})")
        check(order_of("Ben").get("status") == "ended" and IE.get_interaction("Ben") is None,
              f"the order ended, no interaction (got {order_of('Ben').get('status')})")

        print("\n[N6] a bind that keeps failing ends at the deadline")
        approach_world()
        iid, _res = accept(0.0)

        def broken(*a, **k):
            raise RuntimeError("smoke: the bind breaks")
        with patch.object(IE, "start_interaction", broken):
            at(3.9671)
            check(PO.settle_due() == 0 and invite_status(iid)[0] == "approaching",
                  f"at the flip: not bound, still approaching (got {invite_status(iid)})")
            due = PO.due_in_s()
            check(due is not None and near(due, 13.967 - 3.9671, 1e-6),
                  f"the next step is the deadline in 9.9999 s (got {due})")
            at(13.9671)
            PO.settle_due()
        check(invite_status(iid) == ("failed", PO.EXPIRED) and order_of("Ben").get("status") == "ended",
              f"the deadline: failed, expired; the order ended (got {invite_status(iid)}, {order_of('Ben').get('status')})")

        print("\n[N7] a bind that raises after the pair started is kept")
        approach_world()
        iid, _res = accept(0.0)
        pair_id = (order_of("Ben").get("pair") or {}).get("id")
        real_start = IE.start_interaction

        def late_break(*a, **k):
            real_start(*a, **k)
            raise RuntimeError("smoke: a step after the locks breaks")
        with patch.object(IE, "start_interaction", late_break):
            at(3.9671)
            bound = PO.settle_due()
        check(bound == 1 and invite_status(iid)[0] == "accepted",
              f"counted as bound, the invitation accepted (got {bound}, {invite_status(iid)})")
        check((IE.get_interaction("Ben") or {}).get("id") == pair_id, "the pair runs under pair.id")
        at(4.5)
        PO.settle_due()
        check(invite_status(iid)[0] == "accepted" and IE.get_interaction("Ben") is not None,
              f"the next beat fails nothing (got {invite_status(iid)})")
        IE.end_interaction("Ann")

        print("\n[N4] calling it off ends the order as a revision 'ended'")
        approach_world()
        iid, _res = accept(0.0)
        oid = order_of("Ben").get("order_id")
        at(2.0)
        check(IE.cancel_invite(iid) is True, "cancel_invite True")
        check(invite_status(iid)[0] == "cancelled", f"cancelled (got {invite_status(iid)})")
        for name in ("Ann", "Ben"):
            e = order_of(name)
            check((e.get("order_id"), e.get("revision"), e.get("status"), e.get("eta_motion_s"), e.get("flip_motion_s"))
                  == (oid, 2, "ended", 2.0, 2.0), f"{name}: revision 2 ended, eta = flip = 2.0 (got {e.get('revision')}, {e.get('status')})")
        check(at_point("Ben", 103.0, 50.0), f"Ben written where he is drawn (103.0; 50) (got {pos_of('Ben')})")
        at(5.0)
        check(PO.settle_due() == 0 and IE.get_interaction("Ben") is None, "settle at 5.0 binds nothing")

        print("\n[N5] clear_invites_for ends the approach too")
        approach_world()
        iid, _res = accept(0.0)
        at(2.0)
        IE.clear_invites_for("Ann")
        check(invite_status(iid)[0] == "stale" and order_of("Ben").get("status") == "ended",
              f"stale, the order ended (got {invite_status(iid)}, {order_of('Ben').get('status')})")
        at(5.0)
        check(PO.settle_due() == 0 and IE.get_interaction("Ben") is None, "settle at 5.0 binds nothing")


def part_s() -> None:
    from app.core import keyed_lock as KL
    from app.core import npc_actions
    from app.core import pair_orders as PO
    with patch.object(T, "_bake_route", _straight):
        print("\n[S1] another order for the one who stands aborts the approach")
        approach_world()
        iid, _res = accept(0.0)
        oid = order_of("Ben").get("order_id")
        at(2.0)
        walk, why = mo.issue_walk("Ann", *pt(2.0, 2.0))
        check(why == "ok", f"Ann's stroll issued (got {why})")
        check(invite_status(iid) == ("failed", PO.INTERRUPTED), f"failed, interrupted (got {invite_status(iid)})")
        check(order_of("Ann").get("order_id") == (walk or {}).get("order_id"), "Ann keeps her walk in the index")
        check((order_of("Ben").get("order_id"), order_of("Ben").get("status")) == (oid, "ended"), "Ben: the pair order ended")
        at(3.9671)
        check(PO.settle_due() == 0 and IE.get_interaction("Ben") is None, "nothing binds at the flip")

        approach_world()
        iid, _res = accept(0.0)
        oid = order_of("Ben").get("order_id")
        at(2.0)
        seen = []
        real_cancel = PO.cancel

        def spy(inv, reason, **kw):
            seen.append((mo._INDEX_LOCK._is_owned(), getattr(KL._LOCAL, "depth", 0)))
            return real_cancel(inv, reason, **kw)
        start = {"x": 100.0, "y": 0.0, "z": 50.0, "yaw": None, "room_id": "", "level": 0}
        hand = mo.new_order("walk", issued_s=2.0, eta_s=4.0, flip_s=4.0, deadline_s=mo.deadline(2.0, 4.0),
                            actors=[mo.actor_row("Ann", "actor", "", 170, start)],
                            target={"location_id": "", "room_id": "", "x": 102.0, "z": 52.0},
                            speed_m_s=1.5, gait="walk", status="approaching")
        with patch.object(PO, "cancel", spy):
            hand = mo.publish(hand, names=["Ann"], locations=[""])
        check(seen == [(False, 0)], f"cancel ran once, with no lock held (got {seen})")
        check(invite_status(iid) == ("failed", PO.INTERRUPTED), f"displaced: failed, interrupted (got {invite_status(iid)})")
        check(order_of("Ann").get("order_id") == hand["order_id"]
              and (order_of("Ben").get("order_id"), order_of("Ben").get("status")) == (oid, "ended"),
              "Ann keeps the hand-published walk, Ben carries the ended revision")

        print("\n[S4] a position write of the one who stands aborts it")
        approach_world()
        iid, _res = accept(0.0)
        at(2.0)
        C.set_character_pos("Ann", *pt(0.5))
        check(invite_status(iid) == ("failed", PO.INTERRUPTED) and order_of("Ben").get("status") == "ended",
              f"failed, interrupted; the order ended (got {invite_status(iid)})")

        print("\n[K2] a swept invitation in a frozen world ends its order")
        approach_world()
        iid, _res = accept(0.0)
        at(2.0)
        F.W.set_world_frozen(True)
        try:
            from datetime import timedelta
            from app.core.timeutils import utc_now
            with transaction() as conn:
                conn.execute("UPDATE interaction_invites SET created_at=? WHERE invite_id=?",
                             ((utc_now() - timedelta(hours=25)).isoformat(), iid))
            IE._sweep_invites()
            check(IE.get_invite(iid) is None, "the row is swept")
            PO.settle_due()
            check(order_of("Ben").get("status") == "ended" and not mo.walking("Ben"),
                  f"the order ended, Ben not walking (got {order_of('Ben').get('status')})")
        finally:
            F.W.set_world_frozen(False)

        print("\n[S2] the walker in an approach counts as on the way")
        approach_world(origin=HALL)
        iid, _res = accept(0.0)
        o = order_of("Ben")
        check((o.get("kind"), o.get("status"), o.get("eta_motion_s")) == ("pair", "approaching", 3.967),
              f"in the hall: the same order, eta 3.967 (got {o.get('kind')}, {o.get('status')}, {o.get('eta_motion_s')})")
        at(2.0)
        check(mo.walking("Ben"), "walking(Ben) at 2.0")
        refused = RUNS.request("Ben", LAST_TARGET[0])
        check(refused.get("reason") == "journey_already_active", f"a furniture run is refused (got {refused})")
        with patch.object(npc_actions, "_in_chat", lambda n: False):
            check("Ben" not in npc_actions.candidates(), "npc_actions offers Ben nothing")
        check(invite_status(iid)[0] == "approaching", "the approach goes on")
        IE.cancel_invite(iid)
        with patch.object(npc_actions, "_in_chat", lambda n: False):
            check("Ben" in npc_actions.candidates(), "… and offers again once it is called off")

        print("\n[S3] the walking avatar's own furniture click wins")
        with _avatars("Ann", "Ben"):
            approach_world(origin=HALL)
            iid, _res = accept(0.0)
            at(2.0)
            bad = dict(LAST_TARGET[0], action_id="smoke-no-such-action")
            refused = RUNS.request("Ben", bad)
            check(refused.get("status") == "refused" and invite_status(iid)[0] == "approaching",
                  f"a click refused for its definition leaves the approach (got {refused}, {invite_status(iid)})")
            got = RUNS.request("Ben", LAST_TARGET[0])
            check(got.get("status") == "approaching", f"the furniture run is admitted (got {got})")
            check(invite_status(iid) == ("failed", PO.INTERRUPTED), f"failed, interrupted (got {invite_status(iid)})")
        for run in R.live_runs():
            A.cancel(run["actor"], run["execution_id"])

        print("\n[S6] a room-change walk does not block a furniture run")
        from app.core.movement_authority import move_character
        approach_world(origin=HALL)
        loc = LAST_TARGET[0]["location_id"]
        assert C.save_character_profile("Cid", {"character_name": "Cid", "template": "npc-temporary"},
                                        create_new=True)
        C.save_character_current_location("Cid", loc)
        C.save_character_current_room("Cid", "adjacent")
        C.set_character_pos("Cid", 13.5, 8.0)
        moved = move_character("Cid", loc, "hall", timed=True)
        check(order_of("Cid").get("kind") == "walk" and C.get_character_current_room("Cid") == "hall",
              f"Cid on a room-change walk into the hall (got {moved}, {order_of('Cid').get('kind')})")
        got = RUNS.request("Cid", LAST_TARGET[0])
        check(got.get("status") == "approaching", f"the furniture run is admitted (got {got})")
        for run in R.live_runs():
            A.cancel(run["actor"], run["execution_id"])


def part_h() -> None:
    from app.core import pair_orders as PO
    with patch.object(T, "_bake_route", _straight), _avatars("Ann"):
        print("\n[H1] beside a held avatar")
        approach_world()
        iid, _res = accept(0.0)
        o = order_of("Ben")
        ab = actor(o, "Ben").get("access") or {}
        check(near(ab.get("x"), 100.8) and near(ab.get("z"), 50.0), f"Ben's access (100.8; 50) (got {ab})")
        check(actor(o, "Ann").get("held") is True and actor(o, "Ben").get("held") is False, "Ann held, Ben not")
        check(not actor(o, "Ann").get("reports_arrival") and not actor(o, "Ben").get("reports_arrival"),
              "nobody reports its arrival")

        print("\n[H2] the held avatar moved a little: the frame is laid anew at the flip")
        at(2.0)
        C.set_character_pos("Ann", *pt(1.0))
        check(invite_status(iid)[0] == "approaching", "Ann's own report aborts nothing")
        at(3.9671)
        check(PO.settle_due() == 1, "bound at the flip")
        a = (IE.get_interaction("Ann") or {}).get("anchor") or {}
        check(near(a.get("x"), 101.4) and near(a.get("z"), 50.0), f"anchor (101.4; 50) (got {a})")
        check(at_point("Ben", 101.8, 50.0) and at_point("Ann", 101.0, 50.0),
              f"Ben on (101.8; 50), Ann stays on (101; 50) (got {pos_of('Ben')}, {pos_of('Ann')})")
        two = order_of("Ben")
        pa = (two.get("pair") or {}).get("anchor") or {}
        ab = actor(two, "Ben").get("access") or {}
        check(two.get("status") == "active" and near(pa.get("x"), 101.4) and near(ab.get("x"), 101.8),
              f"the active revision carries anchor 101.4 and Ben's access 101.8 (got {pa}, {ab})")
        IE.end_interaction("Ann")

        print("\n[H3] the held avatar went too far")
        approach_world()
        iid, _res = accept(0.0)
        at(2.0)
        C.set_character_pos("Ann", *pt(5.0))
        at(3.9671)
        PO.settle_due()
        check(invite_status(iid) == ("failed", PO.MOVED_ON), f"failed, the other one moved on (got {invite_status(iid)})")

        print("\n[H4] the held avatar's own movement ends nothing, her sleep does")
        approach_world()
        iid, _res = accept(0.0)
        at(2.0)
        check(PO.cancel_for_actor("Ann", "position") is False and PO.cancel_for_actor("Ann", "room") is False
              and invite_status(iid)[0] == "approaching", f"position/room: nothing (got {invite_status(iid)})")
        check(PO.cancel_for_actor("Ann", "sleep") is True, "sleep: handed on")
        check(invite_status(iid) == ("failed", PO.INTERRUPTED) and order_of("Ben").get("status") == "ended",
              f"failed, interrupted; the order ended (got {invite_status(iid)}, {order_of('Ben').get('status')})")


def part_v() -> None:
    from app.core import pair_orders as PO
    from app.core import avatar_position
    from app.routes import play as play_routes
    with patch.object(T, "_bake_route", _straight), _avatars("Ann", "Ben"):
        print("\n[V] two avatars: the walking one reports its arrival")
        approach_world()
        assert C.save_character_profile("Cid", {"character_name": "Cid", "template": "npc-temporary"},
                                        create_new=True)
        C.set_character_pos("Cid", *pt(0.0, 3.0))
        iid, _res = accept(0.0)
        o = order_of("Ben")
        oid = o.get("order_id")
        check(actor(o, "Ben").get("reports_arrival") is True and actor(o, "Ann").get("held") is True
              and actor(o, "Ann").get("reports_arrival") is False, "Ben reports, Ann held and silent")
        at(2.0)
        check(PO.pos_report_mode("Ben", *pt(3.0)) == "quiet", "Ben at (103; 50): quiet")
        answer = avatar_position.judge_report("Ben", {"x": pt(3.0)[0], "z": pt(3.0)[1], "reason": "tick"})
        check(answer.get("ok") is not False and at_point("Ben", 103.0, 50.0), f"written (got {answer}, {pos_of('Ben')})")
        check(invite_status(iid)[0] == "approaching" and order_of("Ben").get("order_id") == oid
              and order_of("Ben").get("kind") == "pair", "still approaching, the same pair order, no cancel")
        check(PO.pos_report_mode("Ann", *pt(0.0)) == "", "Ann's report: ''")
        avatar_position.judge_report("Ann", {"x": pt(0.0)[0], "z": pt(0.0)[1], "reason": "tick"})
        check(invite_status(iid)[0] == "approaching", "Ann's report aborts nothing")
        check(IE.check_can_pair("Ben", "Cid", "") == "Ben is travelling", "a foreign check: Ben is travelling")
        at(3.9671)
        check(PO.settle_due() == 0 and invite_status(iid)[0] == "approaching", "no report: no bind at the flip")
        far = PO.arrived("Ben", oid, *pt(1.4), 0.0, "")
        check(far.get("reason") == "arrive_too_far", f"0.6 m off: arrive_too_far (got {far})")
        ok = PO.arrived("Ben", oid, *pt(0.9), 0.0, "")
        check(ok == {"ok": True}, f"0.1 m off: ok (got {ok})")
        check(PO.pos_report_mode("Ben", *pt(0.9)) == "owned", "after the arrival: owned")
        answer = avatar_position.judge_report("Ben", {"x": pt(2.0)[0], "z": pt(2.0)[1], "reason": "tick"})
        check(answer == {"ok": False, "server_owned": True} and at_point("Ben", 103.0, 50.0),
              f"the route answers server_owned, position unchanged (got {answer}, {pos_of('Ben')})")
        check(PO.settle_due() == 1 and IE.get_interaction("Ben") is not None, "the next settle binds")
        IE.end_interaction("Ann")

        approach_world()
        iid, _res = accept(0.0)
        at(13.9671)
        PO.settle_due()
        check(invite_status(iid) == ("failed", PO.EXPIRED), f"no report until the deadline: expired (got {invite_status(iid)})")

        print("\n[V2] the walking avatar walks off: its client gives the approach up by order id")
        from fastapi import HTTPException
        approach_world()
        iid, _res = accept(0.0)
        oid = order_of("Ben").get("order_id")
        at(2.0)
        with patch.object(play_routes, "_require_avatar", lambda: "Ben"):
            try:
                play_routes._play_interact_cancel_sync({"order_id": "ord-none"})
                check(False, "an order id Ben walks under none: 404")
            except HTTPException as e:
                check(e.status_code == 404, f"an order id Ben walks under none: 404 (got {e.status_code})")
            got = play_routes._play_interact_cancel_sync({"order_id": oid})
        check(got == {"ok": True} and invite_status(iid)[0] == "cancelled",
              f"the pair order's id: ok, cancelled (got {got}, {invite_status(iid)})")
        check((order_of("Ben").get("order_id"), order_of("Ben").get("status")) == (oid, "ended"), "the order ended")


def part_bm() -> None:
    from app.core import pair_orders as PO
    with patch.object(T, "_bake_route", _straight):
        print("\n[B] a restart shifts the approach")
        approach_world()
        iid, _res = accept(0.0)
        rev = order_of("Ben").get("revision")
        mo._write_alive(3.0)
        at(63.0)
        PS._clocks.clear()
        mo.boot()
        o = order_of("Ben")
        check((o.get("issued_motion_s"), o.get("eta_motion_s"), (o.get("scene") or {}).get("clip_at_motion_s"))
              == (60.0, 63.967, 60.0), f"issued 60, eta 63.967, clip_at 60 (got {o.get('issued_motion_s')}, "
              f"{o.get('eta_motion_s')}, {(o.get('scene') or {}).get('clip_at_motion_s')})")
        check((o.get("revision"), o.get("boot_alive_s"), o.get("status")) == (rev + 1, 3.0, "approaching"),
              f"revision + 1, boot_alive_s 3.0 (got {o.get('revision')}, {o.get('boot_alive_s')})")
        check((stored(iid).get("order") or {}).get("revision") == rev + 1, "order_json holds the shifted order")
        mo._write_alive(3.0)
        at(63.5)
        mo.boot()
        check(order_of("Ben").get("revision") == rev + 1, "a second boot against the same stamp shifts nothing")

        print("\n[M] an approach from before E5 fails at the boot")
        approach_world()
        iid = IE.create_invite("Ann", "Ben", "smoke-hug")
        IE._set_invite_status(iid, "approaching", expected_status="pending")
        _stored_point_journey("Ben", pt(3.0))
        mo.boot()
        check(invite_status(iid) == ("failed", PO.INTERRUPTED), f"failed, interrupted (got {invite_status(iid)})")
        check("journey" not in (C.get_character_profile("Ben") or {}), "Ben's journey is gone")

        print("\n[M2] a stored point journey is dropped at the boot")
        approach_world()
        _stored_point_journey("Ben", pt(3.0))
        check(((C.get_character_profile("Ben") or {}).get("journey") or {}).get("journey_id") == "old-point",
              "the fixture stored Ben's point journey")
        seen: list[str] = []

        class _Grab(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                seen.append(record.getMessage())

        grab = _Grab(level=logging.INFO)
        T.logger.addHandler(grab)
        old_level = T.logger.level
        T.logger.setLevel(logging.INFO)
        try:
            mo.boot()
        finally:
            T.logger.removeHandler(grab)
            T.logger.setLevel(old_level)
        prof = C.get_character_profile("Ben") or {}
        check("journey" not in prof and (prof.get("movement_target") or "") == "",
              f"no journey, no movement target (got {prof.get('journey')}, {prof.get('movement_target')!r})")
        check("Journey cancelled: Ben (e5_migration)" in seen, f"logged as e5_migration (got {seen})")


def _stored_point_journey(name: str, goal: tuple[float, float]) -> None:
    """A point journey as a server before E5 stored it — written straight
    into the profile, the way it would sit in a world DB at the first boot."""
    from app.core.keyed_lock import keyed_lock
    here = pos_of(name)
    with keyed_lock("character_profile", name):
        prof = C.get_character_profile(name)
        prof["journey"] = {"target": "", "target_point": {"x": goal[0], "z": goal[1]},
                           "waypoints": [[here[0], here[1], 0.0], [goal[0], goal[1], 2.143]],
                           "started_at_s": F.MOTION[0], "speed_m_s": 1.4, "entry_edge": None,
                           "journey_id": "old-point"}
        prof["movement_target"] = ""
        check(C.save_character_profile(name, prof), f"{name}'s point journey stored")


def main() -> int:
    for part in (part_k1, part_k2, part_k3, part_t, part_a, part_t2, part_t3_t4, part_f1, part_p, part_p1b, part_p4, part_b,
                 part_n, part_s, part_h, part_v, part_bm):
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
