#!/usr/bin/env python3
"""Approach arrival beat, ticker wake-up and the compose/geometry memos.

Usage: ./.venv/bin/python scripts/smoke_travel_beat.py

Runs on a private temp storage (paths.init before any world-DB import); every
DB reader is patched, nothing is composed for real. The MOTION clock
(``timeutils.motion_time`` / ``motion_rate`` — real seconds the world has run
unfrozen) is pinned; movement runs in REAL time since 2026-11-05
(plan-bewegung-echtzeit.md), so the game clock's factor appears below only to
show that it changes nothing about a walk or an entry clip.

Hand-derived expectations (fixed tick 10 s since plan E6 Task 7, early beat
+0.1 s, motion now M = 1000.0, a 1.4 m leg baked at 1.4 m/s = 1 real
second). Since plan E3 Task 7 a furniture approach walks no journey: its
beats come from the run's own times (due_in_s); since plan E6 an overland
journey's early beats come from its published travel ORDER
(``travel_orders.due_in_s``), never from the journey row itself:
- no journeys                                   -> 10.0
- an (old) furniture journey 1 real s to go     -> 10.0
- a journey row without an order                 -> 10.0 (the row gives no beat)
- a frozen world (motion rate 0)                 -> 10.0
- a run's next step in 2 real s                  -> 2 + 0.1 = 2.1
- the same at factor 4                           -> 2.1 (due_in_s is REAL seconds)
- a step already overdue                         -> 0.1

Plan E6 Task 7 (the 10 s beat with special beats at a journey's crossing and
arrival). Each case files hand-made orders straight into the motion-order
index (``motion_orders.index_put``) at motion now M, nothing else is due. A
ticker pass is simulated by ``serve(t)`` = what ``advance_all_journeys``
records (``travel_engine._SERVED`` = (t, the live travel order ids)); a due
time counts until a pass judged at or after it, or while its order is unseen:
[B1] a travel order with eta M + 3.0             -> 3.0 + 0.1 = 3.1
[B2] cross M + 1.5, eta M + 30                   -> 1.5 + 0.1 = 1.6; after the
     beat at M + 1.6 the crossing is past, the rest to the arrival is
     30 - 1.6 = 28.4 s > 10                      -> min(28.4 + 0.1, 10) = 10
[B3] the beat schedule from M with eta M + 3.0: the first beat at or after
     the arrival is at M + 3.1 = eta + 0.1 (the arrival happens in it). At
     cf9e9602f the beat was a fixed 5 s, so that beat came at M + 5 =
     eta + 2, up to 5 s after the arrival.
[B4] idle, no order at all                       -> 10
[B5] the arrival is due but not set: the beat at M + 3.1 runs the REAL
     advance_all_journeys with an owned journey whose owner guard yields
     allowed = False (_execution_context). The guard is asked, no position
     is written, the order stays live and unchanged (eta M + 3), and the
     pass records (M + 3.1, {t5}). M + 3.1 >= eta, so the eta is served:
     the next plan at M + 3.1 is 10, not 0.1 (no 0.1 s beat loop).
[B6] _at_goal at speed 1.4 m/s: the window is _GOAL_WINDOW_S x speed =
     5.0 x 1.4 = 7.0 m, independent of the tick (10 s would give 14 m):
     remaining 6.9 m -> True, 7.1 m -> False (unchanged against cf9e9602f,
     where the window was the 5 s tick x 1.4 = 7.0 m).
[B7] (review R3 W3) a live walk flipping at M + 60 and nothing else: the
     walk keeps the heartbeat cadence -> min(60 + 0.1, 10, HEARTBEAT_S 5.0)
     = 5.0. A ticker loop over 12 s (beats at M, M + 5, M + 10, each one
     running motion_orders.heartbeat) never lets now - motion_alive_s grow
     past 5.0 (sampled every 0.5 s; with a 10 s beat it would reach 9.5).
     Only a live travel with eta M + 60 -> 10 (a travel is not counted by
     _live_count: it needs no heartbeat).
[B8] (review I1) a pass that runs ACROSS a due time leaves it unserved.
     eta M + 3, pass at M -> 3.1; a woken pass at M + 2.95 -> 3 - 2.95 + 0.1
     = 0.15; a pass that starts at M + 2.98 (< eta) and plans at M + 3.02
     -> max(0, 3 - 3.02) + 0.1 = 0.1 (at 7bdec9236 the eta counted as
     planned before and dropped: 10); the pass at M + 3.12 >= eta -> 10.
     The crossing alike: cross M + 1.5, pass from M + 1.45, plan at
     M + 1.55 -> 0.1. An order published after the pass at M + 5 with eta
     M + 4 (already past) is unseen -> due now, 0.1; the next pass at
     M + 5.1 saw it -> 10. due_in_s is a pure read: eta M + 3, now M + 3.5,
     served at M + 2 -> 3 - 3.5 = -0.5, twice.
[B9] (final review M2) a pass whose DB read raises still records what it
     judged. eta M + 3, pass at M -> 3.1; the pass at M + 3.1 raises in
     list_locations (its first read) -> _SERVED = (M + 3.1, {t9r}), and
     M + 3.1 >= eta serves the eta: the next plan is 10, the regular beat.
     Before the fix (_SERVED written after the three reads, ebce7c4d5) the
     record stayed (M, {t9r}) and the plan was max(0, 3 - 3.1) + 0.1 = 0.1
     on every pass — the ticker looped while the read kept failing.
The ticker advances the runs only when a step is due (due <= 0), and then
only the due ones (advance(due_only=True)).
due_in_s (REAL seconds, from the run's absolute motion seconds), motion
now = M + 1, game now = last game stamp + 1 game s:
- an entry with flip_s M + 2                     -> 2 - 1 = 1
- the same at factor 4                           -> 1 (flip = motion clock)
- combined phase 5 game s, 2 elapsed, factor 1   -> (5 - 2 - 1) / 1 = 2
- the same at factor 2                           -> (5 - 2 - 1) / 2 = 1
- an NPC walking, eta_s M + 3, deadline M + 13   -> 3 - 1 = 2
- the earliest wins (factor 1)                   -> 1; an active plain pose
  run waits on no clock                          -> None
A woken ticker starts its next pass at once instead of after its 10 s sleep.
places._compose and room_stand.room_geometry compose once per scene
fingerprint, recompose when it moves, and hand out private copies; since
da084dc88 the fingerprint is the narrowed one (compose_recorded /
narrowed_fingerprint) and places.invalidate() leaves the composed markers.
"""
import asyncio
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import paths

paths.init(Path(tempfile.mkdtemp(prefix="smoke-travel-beat-")))

from app.core import places, room_stand, timeutils, travel_engine as T  # noqa: E402
from app.core.game_time import GameTime  # noqa: E402

NOW = GameTime.parse("Y0003-D054T11:00:00")
LATER = GameTime.parse("Y0003-D054T11:00:01")
M = 1000.0
failures = []


def check(label, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + label + ("" if ok else f"   [{detail}]"))
    if not ok:
        failures.append(label)


def row(journey_id, *, approach=True, started=M):
    # 1.4 m at 1.4 m/s: arrival 1 real second after the start. `approach`: a
    # journey a prop-action run walked before plan E3 (its owner kind).
    journey = dict(journey_id=journey_id, started_at_s=started,
                   waypoints=[[0.0, 0.0, 0.0], [1.4, 0.0, 1.0]])
    if approach:
        journey.update(execution_kind="prop_action", execution_ref="run-old")
    return dict(name=journey_id, journey=journey)


class Engine:
    """Stand-in for the prop-action engine the ticker finds in sys.modules."""

    def __init__(self, due):
        self.due, self.advanced = due, []

    def due_in_s(self, now):
        return self.due

    def advance(self, now, *, due_only=False):
        self.advanced.append((now, due_only))


def clocks(*, factor=1.0, rate=1.0, motion=M, game=NOW):
    """Pin the motion clock, its rate and the game clock (+ its factor)."""
    return (patch.object(timeutils, "motion_time", return_value=motion),
            patch.object(timeutils, "motion_rate", return_value=rate),
            patch.object(timeutils, "game_speed_factor", return_value=factor),
            patch.object(T, "game_time", return_value=game))


def beat(rows, *, factor=1.0, rate=1.0, motion=M, engine=None):
    c = clocks(factor=factor, rate=rate, motion=motion)
    with patch("app.models.character.list_active_journeys", return_value=rows), \
            c[0], c[1], c[2], c[3], \
            patch.object(T, "_prop_action_engine", return_value=engine):
        return T._next_beat_s()


def beats():
    check("no journeys -> fixed 10 s", beat([]) == 10.0, beat([]))
    got = beat([row("a")])
    check("an approach journey gives no early beat any more", got == 10.0, got)
    got = beat([row("o", approach=False)])
    check("a journey row without an order gives no early beat", got == 10.0, got)
    got = beat([row("a")], rate=0.0)
    check("frozen world keeps the fixed beat", got == 10.0, got)


def entry_beats():
    got = beat([], engine=Engine(2.0))
    check("entry ends in 2 real s, factor 1 -> 2.1 s", abs(got - 2.1) < 1e-9, got)
    got = beat([], factor=4.0, engine=Engine(2.0))
    check("entry ends in 2 real s, factor 4 -> 2.1 s", abs(got - 2.1) < 1e-9, got)
    got = beat([], engine=Engine(-0.5))
    check("an overdue entry -> 0.1 s", got == 0.1, got)
    check("no timed run keeps the fixed beat", beat([], engine=Engine(None)) == 10.0)
    for due, expected in ((0.0, 1), (-1.0, 1), (0.5, 0), (None, 0)):
        engine = Engine(due)
        with patch.object(T, "_prop_action_engine", return_value=engine), \
                patch.object(T, "game_time", return_value=NOW):
            T._advance_due_prop_actions()
        check(f"due {due} -> {expected} advance call(s)", len(engine.advanced) == expected, engine.advanced)
        check(f"due {due}: only the due runs (due_only)", all(only for _now, only in engine.advanced),
              engine.advanced)


def due_steps():
    from app.core import prop_action_engine as A
    stamp = NOW.canonical()
    base = dict(execution_id="run-x", actor="a", members=[])
    entry = dict(base, status="approaching", phase="entry", definition=dict(ability="pose"),
                 data=dict(last_game=stamp, last_motion=M, flip_s=M + 2))
    combined = dict(base, status="active", phase="drink",
                    definition=dict(ability="combined", phases=[dict(id="prepare", duration_game_s=1),
                                                               dict(id="drink", duration_game_s=5)]),
                    data=dict(last_game=stamp, last_motion=M, phase_elapsed=2.0))
    walking = dict(base, status="approaching", phase="", definition=dict(ability="pose"),
                   data=dict(last_game=stamp, last_motion=M, arrived=[], eta_s={"a": M + 3},
                             deadline_s=M + 13))
    sitting = dict(base, status="active", phase="active", definition=dict(ability="pose"),
                   data=dict(last_game=stamp, last_motion=M))
    for runs, factor, expected in (([entry], 1.0, 1), ([entry], 4.0, 1), ([combined], 1.0, 2),
                                   ([combined], 2.0, 1), ([walking], 1.0, 2),
                                   ([combined, entry, walking], 1.0, 1), ([sitting], 1.0, None)):
        with patch.object(A.store, "live_runs", return_value=runs), \
                patch.object(timeutils, "motion_time", return_value=M + 1), \
                patch.object(A, "_meters", return_value=[]), \
                patch.object(A, "game_speed_factor", return_value=factor):
            got = A.due_in_s(LATER)
        check(f"due_in_s at factor {factor} -> {expected}", got == expected, got)


def wake():
    passes = []

    async def scenario():
        ticker = T.TravelTicker()
        with patch.object(T, "advance_all_journeys", lambda: passes.append(time.monotonic())), \
                patch("app.core.pair_orders.settle_due", lambda: None), \
                patch.object(T, "_advance_due_prop_actions", lambda: None), \
                patch.object(T, "_next_beat_s", return_value=10.0):
            await ticker.start()
            for _ in range(50):
                if passes:
                    break
                await asyncio.sleep(0.01)
            woken = time.monotonic()
            # Thread-safe on purpose: the real caller is a request worker thread.
            await asyncio.to_thread(ticker.wake)
            for _ in range(100):
                if len(passes) >= 2:
                    break
                await asyncio.sleep(0.01)
            await ticker.stop()
            return woken

    woken = asyncio.run(scenario())
    check("a woken ticker runs its next pass within 0.5 s, not after 10 s",
          len(passes) >= 2 and passes[1] - woken < 0.5, passes)


def memos():
    # Since da084dc88 both memos key on the props their own compose read: the key comes from
    # ``scene_recipe.compose_recorded`` and a hit is checked with ``narrowed_fingerprint`` (their own rules are
    # smoke_places_read_set.py's). Here both seams return the fixture's fingerprint; ``places.invalidate()``
    # drops only the TTL inventory since then ("the composed markers stay"), so it composes nothing.
    loc = {"id": "l", "pos_x": 0.0, "pos_z": 0.0, "rooms": []}
    fingerprint = ["f1"]
    composed = []

    def keyed(_loc, _lid, compose):
        return compose(), frozenset(), fingerprint[0]

    def fresh(location_id, location):
        composed.append(location_id)
        return {"r": [{"id": "p", "slots": [[1.0, 2.0]]}]}

    places.invalidate()
    with patch("app.models.world.get_location_by_id", return_value=loc), \
            patch("app.core.scene_recipe.compose_recorded", side_effect=keyed), \
            patch("app.core.scene_recipe.narrowed_fingerprint", side_effect=lambda *_: fingerprint[0]), \
            patch.object(places, "_compose_fresh", side_effect=fresh):
        first = places._compose("l")
        first["r"][0]["slots"][0][0] = 99.0
        second = places._compose("l")
        check("places: one compose per fingerprint", len(composed) == 1, composed)
        check("places: callers get private copies", second["r"][0]["slots"][0][0] == 1.0, second)
        fingerprint[0] = "f2"
        places._compose("l")
        check("places: a moved fingerprint recomposes", len(composed) == 2, composed)
        places.invalidate()
        places._compose("l")
        check("places: invalidate() keeps the memo (da084dc88)", len(composed) == 2, composed)

    geometry = []

    def geometry_fresh(location, room_id):
        geometry.append(room_id)
        return ([(0.0, 0.0), (4.0, 0.0), (4.0, 4.0)], [], [])

    fingerprint[0] = "g1"
    with patch("app.models.world.get_location_by_id", return_value=loc), \
            patch("app.core.scene_recipe.compose_recorded", side_effect=keyed), \
            patch("app.core.scene_recipe.narrowed_fingerprint", side_effect=lambda *_: fingerprint[0]), \
            patch.object(room_stand, "_room_geometry_fresh", side_effect=geometry_fresh):
        a = room_stand.room_geometry("l", "r")
        a[0][0] = (9.0, 9.0)
        b = room_stand.room_geometry("l", "r")
        room_stand.room_geometry("l", "other")
        check("geometry: one compose per room and fingerprint", geometry == ["r", "other"], geometry)
        check("geometry: callers get private copies", b[0][0] == (0.0, 0.0), b)
        fingerprint[0] = "g2"
        room_stand.room_geometry("l", "r")
        check("geometry: a moved fingerprint recomposes", geometry == ["r", "other", "r"], geometry)


def e6_beats():
    """Plan E6 Task 7, [B1]-[B7] of the docstring."""
    from app.core import db
    from app.core import motion_orders as MO
    from app.core import travel_orders as TO
    db.init_schema()

    def reset():
        with MO._INDEX_LOCK:
            MO._INDEX.clear()
        T._SERVED = None
        MO._last_alive[0] = None

    def travel(oid, eta, cross=None):
        order = dict(order_id=oid, kind="travel", status="walking", eta_motion_s=eta,
                     travel={} if cross is None else dict(cross_motion_s=cross))
        MO.index_put(order, [oid])
        return order

    def serve(motion):
        # What advance_all_journeys records when its pass judges at `motion`.
        T._SERVED = (motion, TO.live_ids())

    def plan(motion):
        c = clocks(motion=motion)
        with c[0], c[1], c[2], c[3], \
                patch.object(T, "_prop_action_engine", return_value=None), \
                patch("app.core.pair_orders.due_in_s", return_value=None), \
                patch("app.core.pose_scene.next_end_in_s", return_value=None):
            return T._next_beat_s()

    reset()
    travel("t1", M + 3.0)
    serve(M)
    got = plan(M)
    check("[B1] eta in 3.0 s -> 3.1", abs(got - 3.1) < 1e-9, got)

    reset()
    travel("t2", M + 30.0, cross=M + 1.5)
    serve(M)
    got = plan(M)
    check("[B2] cross in 1.5 s, eta in 30 s -> 1.6", abs(got - 1.6) < 1e-9, got)
    serve(M + got)
    got = plan(M + got)
    check("[B2] after the crossing's beat: min(28.5, 10) -> 10", got == 10.0, got)

    reset()
    travel("t3", M + 3.0)
    now, beats_at = M, []
    serve(now)
    while now < M + 20.0:
        now += plan(now)
        serve(now)
        beats_at.append(now)
    first = next(t for t in beats_at if t >= M + 3.0)
    check("[B3] the arrival's beat is at eta + 0.1", abs(first - (M + 3.1)) < 1e-9, beats_at)

    reset()
    check("[B4] idle, no order -> 10", plan(M) == 10.0, plan(M))

    reset()
    order = travel("t5", M + 3.0)
    serve(M)
    at = M + plan(M)
    check("[B5] beat at eta + 0.1", abs(at - (M + 3.1)) < 1e-9, at)
    # The pass at M + 3.1 runs for real; the owner guard refuses the arrival
    # (_execution_context yields allowed = False).
    from contextlib import contextmanager
    guarded, written = [], []

    @contextmanager
    def refuse(name, journey):
        guarded.append(name)
        yield False

    journey = dict(journey_id="j5", order_id="t5", target="loc-b", started_at_s=M,
                   waypoints=[[0.0, 0.0, 0.0], [4.2, 0.0, 3.0]],
                   execution_kind="party_intent", execution_ref="trip-5")
    active = [dict(name="t5", journey=journey, movement_target="loc-b", current_location="")]
    with patch.object(timeutils, "motion_time", return_value=at), \
            patch("app.models.world.list_locations", return_value=[]), \
            patch("app.models.character.list_available_characters", return_value=["t5"]), \
            patch("app.models.character.list_active_journeys", return_value=active), \
            patch("app.models.character.set_character_pos",
                  side_effect=lambda *a, **k: written.append(a) or {}), \
            patch.object(T, "get_journey", lambda name, profile=None: journey), \
            patch.object(T, "_execution_owner",
                         return_value=T.JourneyExecutionOwner(refuse, lambda *a: (True, ""))), \
            patch.object(T, "_note_positions", lambda *a: None):
        T.advance_all_journeys()
    check("[B5] the owner guard was asked and wrote nothing", guarded == ["t5"] and not written,
          (guarded, written))
    with MO._INDEX_LOCK:
        entry = MO._INDEX.get("t5")
    check("[B5] the refused order stays live, unchanged (eta M + 3)",
          entry is not None and entry[0] is order and entry[1] is None
          and order["eta_motion_s"] == M + 3.0, entry)
    check("[B5] the pass recorded what it judged: (M + 3.1, {t5})",
          T._SERVED == (at, frozenset({"t5"})), T._SERVED)
    got = plan(at)
    check("[B5] a refused arrival's served eta is not due again -> 10", got == 10.0, got)
    serve(at + 10.0)
    check("[B5] ... nor on the plan after that", plan(at + 10.0) == 10.0)

    # [B8] (review I1) a pass that runs across a due time leaves it unserved.
    reset()
    travel("t8", M + 3.0)
    serve(M)
    got = plan(M)
    check("[B8] planned at M, eta M + 3 -> 3.1", abs(got - 3.1) < 1e-9, got)
    serve(M + 2.95)
    got = plan(M + 2.95)
    check("[B8] a woken pass at M + 2.95 -> 0.05 + 0.1 = 0.15", abs(got - 0.15) < 1e-9, got)
    serve(M + 2.98)
    got = plan(M + 3.02)
    check("[B8] a pass from M + 2.98 planning at M + 3.02 -> due now, 0.1 (was 10)",
          abs(got - 0.1) < 1e-9, got)
    serve(M + 3.12)
    got = plan(M + 3.12)
    check("[B8] the next pass at M + 3.12 >= eta served it -> 10", got == 10.0, got)
    reset()
    travel("t8c", M + 30.0, cross=M + 1.5)
    serve(M + 1.45)
    got = plan(M + 1.55)
    check("[B8] the crossing alike: pass from M + 1.45, plan at M + 1.55 -> 0.1",
          abs(got - 0.1) < 1e-9, got)
    # An order the last pass did not see counts even with a past due time.
    reset()
    serve(M + 5.0)
    travel("t9", M + 4.0)
    got = plan(M + 5.0)
    check("[B8] published after the pass, eta already past -> due now, 0.1",
          abs(got - 0.1) < 1e-9, got)
    serve(M + 5.1)
    got = plan(M + 5.1)
    check("[B8] the next pass saw it -> 10", got == 10.0, got)
    # due_in_s is a pure read: asking twice gives the same answer (review M1).
    reset()
    travel("t10", M + 3.0)
    first = TO.due_in_s(M + 3.5, served_s=M + 2.0, served_ids={"t10"})
    again = TO.due_in_s(M + 3.5, served_s=M + 2.0, served_ids={"t10"})
    check("[B8] due_in_s is pure: -0.5 twice", first == again == -0.5, (first, again))

    # [B9] (final review M2) a failing read still records the pass.
    reset()
    travel("t9r", M + 3.0)
    serve(M)
    at9 = M + plan(M)
    check("[B9] beat at eta + 0.1", abs(at9 - (M + 3.1)) < 1e-9, at9)
    raised = []
    with patch.object(timeutils, "motion_time", return_value=at9), \
            patch("app.models.world.list_locations",
                  side_effect=RuntimeError("database is locked")):
        try:
            T.advance_all_journeys()
        except RuntimeError as e:
            raised.append(str(e))
    check("[B9] the read's error still reaches the ticker", raised == ["database is locked"], raised)
    check("[B9] the failed pass recorded (M + 3.1, {t9r})",
          T._SERVED == (at9, frozenset({"t9r"})), T._SERVED)
    got = plan(at9)
    check("[B9] the served eta is not due again -> 10 (was 0.1 per pass)", got == 10.0, got)

    journey = dict(waypoints=[[0.0, 0.0, 0.0], [100.0, 0.0, 1.0]], speed_m_s=1.4)
    near = T._at_goal(journey, dict(total_m=100.0, progress_m=100.0 - 6.9))
    far = T._at_goal(journey, dict(total_m=100.0, progress_m=100.0 - 7.1))
    check("[B6] remaining 6.9 m at 1.4 m/s is the goal (window 7 m)", near is True, near)
    check("[B6] remaining 7.1 m at 1.4 m/s is not (window 7 m, not 14 m)", far is False, far)

    reset()
    MO.index_put(dict(order_id="w7", kind="walk", status="walking", flip_motion_s=M + 60.0), ["w7"])
    got = plan(M)
    check("[B7] a live walk flipping in 60 s -> HEARTBEAT_S 5.0", got == MO.HEARTBEAT_S == 5.0, got)
    next_beat, now, worst = M, M, 0.0
    while now <= M + 12.0 + 1e-9:
        if now >= next_beat - 1e-9:
            with patch.object(timeutils, "motion_time", return_value=now):
                MO.heartbeat()
            next_beat = now + plan(now)
        alive = MO.read_alive()
        worst = max(worst, now - (alive if alive is not None else float("-inf")))
        now += 0.5
    check("[B7] over 12 s of beats now - motion_alive_s never exceeds 5.0", worst <= 5.0 + 1e-9, worst)
    reset()
    travel("t7", M + 60.0)
    serve(M)
    got = plan(M)
    check("[B7] only a live travel with eta in 60 s -> 10 (no heartbeat beat)", got == 10.0, got)
    reset()


def main():
    beats()
    e6_beats()
    entry_beats()
    due_steps()
    wake()
    memos()
    if failures:
        print(f"\n{len(failures)} check(s) failed")
        sys.exit(1)
    print("\nOK — all checks passed")


if __name__ == "__main__":
    main()
