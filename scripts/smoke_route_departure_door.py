#!/usr/bin/env python3
"""Smoke run: a journey leaves its walled start room through the room's
outside door instead of cutting its walls (plan E7 task 6, decision 6).

Runs against a THROWAWAY storage directory — never touches a real world.

Why: ``nav_grid`` knows no walls. It only blocks location boundaries and
exempts the boundary of each ``route()`` call's start, so a character in a
walled ground-floor room used to set off on a straight line through the wall.
The route now begins start → inner door point → outer door point, and when
the stretch outer point → next point (the fenced plot's gate, else the goal)
crosses the detour polygon (the building contour when the door lies on it,
else the start room's own outline) it walks round the polygon's corners,
offset 0.5 m outwards.

Rules every expectation below is derived from BY HAND:

  * Fixtures are REAL locations composed by ``scene_recipe`` (no stubbed
    geometry except [D5]): a room layout ``x=-5, y=-5, w=10, d=10`` is the
    square x, z ∈ [−5, 5]; its door ``S`` at 0.5 sits at (0, 5) with
    outward (0, 1), ``E`` at 0.5 at (5, 0) with outward (1, 0); ``map3d.outline``
    is the level-0 contour (corner order (−5,−5), (5,−5), (5,5), (−5,5) —
    edge 2 is (5,5)→(−5,5), the one the door (0, 5) lies on).
  * Door points: inner = at_world − outward·0.5, outer = at_world +
    outward·0.5. Door (0, 5): (0, 4.5) and (0, 5.5). Door (5, 0): (4.5, 0) and
    (5.5, 0).
  * Corner offsets (mitre): corner + 0.5·(n1 + n2)/(1 + n1·n2) for the outward
    normals of its two edges; on a square corner n1·n2 = 0, so the corner
    moves by 0.5 along both normals: (5, 5) → (5.5, 5.5), (5, −5) → (5.5, −5.5).
  * The two walking directions start at the two endpoints of the contour
    edge nearest to the door and add the next corner greedily until the
    stretch from the last corner to the target misses the OPEN interior.
  * The world is empty otherwise (flat, no painted terrain), so every leg the
    nav grid routes between two free points is the straight segment.

Cases:

  [D1] loc-h = square x, z ∈ [−5, 5] as boundary AND outline, unfenced, room
       hall walled, one door (0, 5). Start (−2, −2) in hall, goal (50, 0).
       Before the fix (pinned baseline BASE_REV) the route goes straight
       (−2, −2) → (50, 0) and crosses the east wall at x = 5. Fixed: the
       stretch (0, 5.5) → (50, 0) is z = 5.5 − 0.11 x, it meets z = 5 at
       x = 4.545 ∈ [−5, 5] ⇒ it crosses the contour. East: (5.5, 5.5), then
       (5.5, 5.5) → (50, 0) has x ≥ 5.5 ⇒ free; length 5.5 + √(44.5² + 5.5²)
       = 5.5 + 44.8386 = 50.3386. West: (−5.5, 5.5), (−5.5, −5.5),
       (5.5, −5.5), length 5.5 + 11 + 11 + 44.8386 = 72.3386 ⇒ east.
       Waypoints start (−2, −2), (0, 4.5), (0, 5.5), (5.5, 5.5) ± 0.01, then
       on to the goal, t_cum never falling, last point (50, 0).
  [D2] doors (0, 5) and (5, 0): the door nearer to the goal (50, 0) is
       (5, 0) (distance 45 against √(50² + 5²) = 50.25) ⇒ (4.5, 0), (5.5, 0).
  [D8] the same case gets NO corner: (5.5, 0) → (50, 0) lies at x ≥ 5.5 —
       the route is exactly (−2, −2), (4.5, 0), (5.5, 0), (50, 0).
  [D3] hall without walls (``no_walls``) ⇒ the route of the baseline.
  [D4] hall without an outside door (an inner room) ⇒ the baseline route.
  [D5] hall on level 1 ⇒ the baseline route. The scene recipe would drop a
       level-1 room from the entry geometry anyway, so the entry geometry is
       pinned to the [D1] answer here — the level gate alone must refuse.
       [D3]–[D5] also by hand (holds even when the baseline module cannot
       load): first point (−2, −2), the second on the line (−2, −2) → (50, 0)
       (distance ≤ 0.01), no (0, 4.5)/(0, 5.5) and no offset point
       (|x| = 5.5 or |z| = 5.5).
  [D6] fenced plot loc-g: boundary x ∈ [−10, 10], z ∈ [−10, 8], gate on edge
       2 ((10, 8)→(−10, 8)) at 0.5 = (0, 8); the house outline [−5, 5]², door
       (0, 5). Route (−2, −2), (0, 4.5), (0, 5.5), (0, 8) ± 0.01, then the goal:
       (0, 5.5) → (0, 8) lies at x = 0, z ≥ 5.5, outside the house ⇒ no
       corner; the leg gate → goal does not go through the detour.
  [D7] door facing away: loc-p = plot x, z ∈ [−10, 10] (unfenced), house
       outline [−5, 5]², hall [−5, 5]², door (0, 5); start (−2, −2), goal
       (2, −50). East: (5.5, 5.5) → (2, −50) (x = 5.5 − 3.5 s,
       z = 5.5 − 55.5 s) meets x = 5 at s = 0.1429, z = −2.43 ∈ [−5, 5] ⇒
       crosses ⇒ next corner (5.5, −5.5), from there z < −5.5 ⇒ free; length
       5.5 + 11 + √(3.5² + 44.5²) = 16.5 + 44.6374 = 61.1374. West:
       (−5.5, 5.5) → (2, −50) meets z = −5 at x = −4.08 ⇒ crosses ⇒
       (−5.5, −5.5), then free; length 16.5 + √(7.5² + 44.5²) = 16.5 +
       45.1276 = 61.6276 ⇒ east. Waypoints (−2, −2), (0, 4.5), (0, 5.5),
       (5.5, 5.5), (5.5, −5.5), (2, −50); no segment from (0, 5.5) on enters
       the open square (−5, 5)².
  [D9] fallback chain: (a) [D7] plus loc-n, x ∈ [5.2, 8], z ∈ [−8, −5.2] —
       it holds the corner (5.5, −5.5) but not the outer point (0, 5.5) ⇒
       stage 2 (no corners): first three points (−2, −2), (0, 4.5), (0, 5.5),
       no point with |x| = 5.5 or |z| = 5.5 except (0, 5.5), none inside
       loc-n, last (2, −50). (b) [D7] with ``route_worker.route`` answering None
       for every leg from (5.5, 5.5) ⇒ as (a). (c) also None from (0, 5.5) ⇒
       stage 3 = the route before E7: first (−2, −2), the second on the line
       (−2, −2) → (2, −50), no (0, 4.5)/(0, 5.5), not None. (d) [D1] inside an
       enclosing loc-v (x, z ∈ [−100, 100]) ⇒ the [D1] waypoints (loc-v holds
       the corner AND the outer point ⇒ no stage 2).
  [D10] [D7] without ``map3d.outline`` (contour []) ⇒ the hall outline
       [−5, 5]² is the detour polygon (the door lies on it) ⇒ the [D7] points.
  [D11] [D7] plus a walled level-0 room annex x ∈ [6, 9], z ∈ [−2, 2], door
       S at (7.5, 2) outward (0, 1); start (7.5, 0) in annex, goal (7, −50).
       Door to contour = 7.5 − 5 = 2.5 > 0.3 ⇒ the detour polygon is the
       annex outline. Inner (7.5, 1.5), outer (7.5, 2.5); (7.5, 2.5) →
       (7, −50) meets z = 2 at x = 7.495 ∈ (6, 9) ⇒ crosses. Nearest edge
       (9, 2)→(6, 2), offset ends (5.5, 2.5) and (9.5, 2.5). West: (5.5, 2.5)
       → (7, −50) reaches x > 6 only for s > 1/3, where z = −15 < −2 ⇒ free;
       length 2 + √(1.5² + 52.5²) = 54.5214. East: (9.5, 2.5) → (7, −50)
       drops below x = 9 only for s > 0.2, where z = −8 ⇒ free; length 2 +
       √(2.5² + 52.5²) = 54.5595 ⇒ west. Waypoints (7.5, 0), (7.5, 1.5),
       (7.5, 2.5), (5.5, 2.5), (7, −50).
  [D12] the caller: ``start_journey`` of a character standing at (−2, −2)
       in hall of loc-h ([D1] fixture) to loc-t, a square [−2, 2]² placed at
       (50, 0). Arrival = rim point of loc-t nearest the start = west edge
       x = 48, z clamped to −2 ⇒ goal (48, −2). (0, 5.5) → (48, −2) is
       z = 5.5 − 0.15625 x, meets z = 5 at x = 3.2 ⇒ crosses ⇒ east corner
       (5.5, 5.5), from there x ≥ 5.5 ⇒ free (west would need three corners).
       The stored journey starts (−2, −2), (0, 4.5), (0, 5.5), (5.5, 5.5)
       and ends at (48, −2).

  [D13] stale stored room (review I1): loc-p ([D7] fixture), the character
       stored in hall but standing at (8, 0) — outside the hall outline
       [−5, 5]² (8 > 5), still on the plot. The door route would walk back
       through the east wall to (0, 4.5); instead stage 3 applies: loc-p is
       unfenced (no gate), so the stops are just start and goal and the
       empty world routes the straight segment ⇒ exactly (8, 0), (50, 0),
       equal to the baseline. [D13b] the start (5, 0) lies ON the hall
       outline (rim inclusive ⇒ inside): the door route of [D1] from there,
       (5, 0), (0, 4.5), (0, 5.5), (5.5, 5.5), …, (50, 0) — the corner as in
       [D1] (the stretch (0, 5.5) → (50, 0) is the same).

  [D14] the fallback chain searches no leg twice (review I1): every failed
       leg runs to the nav grid's budget, so a repeated search of the same
       leg is pure cost. ``route_worker.route`` (the one search seam of
        ``travel_engine._route_stops``) is wrapped to count its calls; the
        negative memo is emptied first.
       (a) [D6] fixture (fenced loc-g, gate (0, 8)), every leg that ENDS at
       the goal (50, 0) answers None (an unreachable goal). Stage 1 does not
       run ([D6]: no corner). Stage 2 = start → (0, 4.5) → (0, 5.5) → (0, 8)
       → goal: 4 searches, the last one (gate → goal) fails. Stage 3 would
       be start → gate → goal, and its last leg is the SAME gate → goal ⇒ the
       chain stops: exactly 4 searches, gate → goal searched once, the route
       None. (Before the fix: 4 + 2 = 6 searches, gate → goal twice.)
       (b) [D7] fixture, every leg that STARTS at the second corner
       (5.5, −5.5) answers None. Stage 1 = start → (0, 4.5) → (0, 5.5) →
       (5.5, 5.5) → (5.5, −5.5) → goal: 5 searches, the last fails. Stage 2 =
       start → (0, 4.5) → (0, 5.5) → goal: the first two legs are the ones
       stage 1 already searched (answered from the memo), only (0, 5.5) →
       goal is new ⇒ 6 searches in all, no pair twice, and the stage-2
       route of [D9a]. (Before the fix: 5 + 3 = 8, two pairs twice.)

[D1] also checks the helpers on their own: ``_departure_points`` = the two
door points, ``_detour_polygon`` = the contour (door distance 0 ≤ 0.3),
``_contour_detour`` = [(5.5, 5.5)] for either winding of the square, [] for
the stretch (5.5, 0) → (50, 0) (outside) and for (5, 6) → (5, −50), which runs
along the edge x = 5 (the rim, not the open interior). [D9a]/[D9d] check
``_corner_in_foreign_place`` itself: true for loc-n, false for loc-v.

Baseline: the pre-fix ``_bake_route`` is loaded from
``git show BASE_REV:app/core/travel_engine.py`` into a throwaway module
(pattern of ``smoke_worldmap_profile_loads.load_head_module``); when that is
not possible only the hand expectations run.

Usage:  ./.venv/bin/python scripts/smoke_route_departure_door.py
"""
import importlib.util
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

STORAGE = Path(tempfile.mkdtemp(prefix="route-departure-smoke-"))
os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(prefix="route-departure-clips-")

from app.core import paths  # noqa: E402
paths.init(STORAGE)
from app.core import db  # noqa: E402
db.init_schema()

from app.core import nav_grid  # noqa: E402
from app.core import route_worker  # noqa: E402
from app.core import travel_engine as T  # noqa: E402
from app.core import worldmap_payload  # noqa: E402
from app.models import world as WM  # noqa: E402

#: The commit before plan E7 task 6 — the route as it was.
BASE_REV = "c030f74c21305782c15e76057652a322cd78f231"

FAILURES = []
CHECKED = 0


def check(label, cond, detail=""):
    global CHECKED
    CHECKED += 1
    ok = bool(cond)
    print(f"  {'✓' if ok else '✗'} {label}" + (f": {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def load_base_module():
    """The PRE-FIX travel_engine (BASE_REV) as a throwaway module, or None."""
    try:
        out = subprocess.run(["git", "show", f"{BASE_REV}:app/core/travel_engine.py"],
                             cwd=str(REPO), capture_output=True, text=True, timeout=60)
    except Exception as e:  # noqa: BLE001
        print(f"  --  git unavailable ({e}) — baseline comparison skipped")
        return None
    if out.returncode != 0 or not out.stdout:
        print(f"  --  {BASE_REV[:9]}:app/core/travel_engine.py unavailable — baseline skipped")
        return None
    path = Path(tempfile.mkdtemp(prefix="route-departure-base-")) / "te_base.py"
    path.write_text(out.stdout, encoding="utf-8")
    try:
        spec = importlib.util.spec_from_file_location("te_base", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["te_base"] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception as e:  # noqa: BLE001
        print(f"  --  baseline module does not load ({e}) — baseline skipped")
        return None


BASE = load_base_module()


# -- fixtures ---------------------------------------------------------------

def sq(h):
    return [[-h, -h], [h, -h], [h, h], [-h, h]]


DOOR_S = {"edge": "S", "at": 0.5, "width_m": 1.2, "type": "door", "to": "outside"}
DOOR_E = {"edge": "E", "at": 0.5, "width_m": 1.2, "type": "door", "to": "outside"}


def hall(openings, **layout):
    lay = {"x": -5.0, "y": -5.0, "w": 10.0, "d": 10.0, "level": 0,
           "openings": list(openings)}
    lay.update(layout)
    return {"id": "hall", "name": "Hall", "layout": lay}


def annex():
    return {"id": "annex", "name": "Annex", "layout": {
        "x": 6.0, "y": -2.0, "w": 3.0, "d": 4.0, "level": 0, "openings": [DOOR_S]}}


def loc(lid, boundary, rooms=(), outline=None, pos=(0.0, 0.0), gates=None):
    m3 = {"boundary": boundary}
    if outline is not None:
        m3["outline"] = outline
    if gates:
        m3["boundary_openings"] = gates
    return {"id": lid, "name": lid, "description": "", "pos_x": pos[0],
            "pos_z": pos[1], "yaw_deg": 0.0, "map3d": m3, "rooms": list(rooms)}


def world(*locs):
    """Make the world BE exactly these locations (test fixture)."""
    WM.replace_all_locations(list(locs))


def loc_h(rooms=None):
    return loc("loc-h", sq(5), rooms if rooms is not None else [hall([DOOR_S])], sq(5))


def loc_p(rooms=None, outline=True):
    return loc("loc-p", sq(10), rooms if rooms is not None else [hall([DOOR_S])],
               sq(5) if outline else None)


# -- route helpers ----------------------------------------------------------

def bake(start, goal, lid, room):
    """The new _bake_route with the start room; on the pre-fix signature the
    keyword does not exist and the call falls back to the old one (so the
    cases that expect the old route stay green on the baseline)."""
    current = WM.get_location_by_id(lid)
    try:
        wps, _speed = T._bake_route(start, goal, current, start_room=room)
    except TypeError:
        wps, _speed = T._bake_route(start, goal, current)
    return wps


def base_bake(start, goal, lid):
    if BASE is None:
        return None
    wps, _speed = BASE._bake_route(start, goal, WM.get_location_by_id(lid))
    return wps


def pts(wps):
    return [(float(w[0]), float(w[1])) for w in (wps or [])]


def near(p, q, eps=0.01):
    return math.dist(p, q) <= eps


def prefix_is(wps, expected, eps=0.01):
    got = pts(wps)
    return len(got) >= len(expected) and all(near(g, e, eps) for g, e in zip(got, expected))


def exactly(wps, expected, eps=0.01):
    got = pts(wps)
    return len(got) == len(expected) and all(near(g, e, eps) for g, e in zip(got, expected))


def t_monotone(wps):
    ts = [float(w[2]) for w in (wps or [])]
    return all(b >= a for a, b in zip(ts, ts[1:]))


def dist_to_line(p, a, b):
    (ax, az), (bx, bz), (px, pz) = a, b, p
    dx, dz = bx - ax, bz - az
    return abs(dx * (pz - az) - dz * (px - ax)) / math.hypot(dx, dz)


def enters_open_square(a, b, h=5.0, samples=4000):
    """Independent check: does segment a→b pass through the OPEN square
    (−h, h)²? Sampled finely with a 1 mm margin."""
    for i in range(samples + 1):
        s = i / samples
        x, z = a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s
        if -h + 1e-3 < x < h - 1e-3 and -h + 1e-3 < z < h - 1e-3:
            return True
    return False


def same_as_base(label, wps, start, goal, lid):
    old = base_bake(start, goal, lid)
    if old is None:
        print(f"  --  {label}: baseline unavailable, hand checks only")
        return
    check(f"{label}: same waypoints as the baseline {BASE_REV[:9]}",
          old is not None and len(old) == len(wps or [])
          and all(abs(a[0] - b[0]) <= 1e-9 and abs(a[1] - b[1]) <= 1e-9
                  for a, b in zip(old, wps)), f"new {wps} old {old}")


def like_pre_e7_by_hand(label, wps, start, goal):
    got = pts(wps)
    check(f"{label}: a route", bool(got), str(wps))
    if not got:
        return
    check(f"{label}: first point = start", near(got[0], start), str(got[0]))
    check(f"{label}: second point on the line start → goal",
          len(got) >= 2 and dist_to_line(got[1], start, goal) <= 0.01, str(got[:2]))
    check(f"{label}: no door point (0, 4.5)/(0, 5.5)",
          not any(near(p, (0.0, 4.5)) or near(p, (0.0, 5.5)) for p in got), str(got))
    check(f"{label}: no contour offset point (|x| or |z| = 5.5)",
          not any(abs(abs(p[0]) - 5.5) <= 0.01 or abs(abs(p[1]) - 5.5) <= 0.01 for p in got),
          str(got))


START = (-2.0, -2.0)
GOAL_E = (50.0, 0.0)
GOAL_S = (2.0, -50.0)


def d1():
    print("[D1] walled hall, door (0, 5), goal (50, 0) — round the east corner")
    world(loc_h())
    old = base_bake(START, GOAL_E, "loc-h")
    if old is not None:
        check("baseline: straight (−2, −2) → (50, 0)",
              exactly(old, [START, GOAL_E]), str(old))
    here = WM.get_location_by_id("loc-h")
    dep = T._departure_points(here, "hall", GOAL_E)
    check("_departure_points = [(0, 4.5), (0, 5.5)]",
          len(dep) == 2 and near(dep[0], (0, 4.5)) and near(dep[1], (0, 5.5)), str(dep))
    poly = T._detour_polygon(worldmap_payload.location_entry_geometry("loc-h"), "hall", (0.0, 5.0))
    check("_detour_polygon = the contour [−5, 5]²", len(poly) == 4
          and {(round(x, 2), round(z, 2)) for x, z in poly} == {(-5, -5), (5, -5), (5, 5), (-5, 5)},
          str(poly))
    det = T._contour_detour((0.0, 5.5), GOAL_E, poly, (0.0, 5.0))
    check("_contour_detour = [(5.5, 5.5)] (east 50.3386 < west 72.3386)",
          len(det) == 1 and near(det[0], (5.5, 5.5)), str(det))
    # Same square, opposite winding: the outward normals follow the sign
    # of the area, so the corners are identical.
    det_cw = T._contour_detour((0.0, 5.5), GOAL_E, list(reversed(poly)), (0.0, 5.0))
    check("_contour_detour on the reversed winding = [(5.5, 5.5)]",
          len(det_cw) == 1 and near(det_cw[0], (5.5, 5.5)), str(det_cw))
    check("_contour_detour: (5.5, 0) → (50, 0) runs along nothing ⇒ []",
          T._contour_detour((5.5, 0.0), GOAL_E, poly, (5.0, 0.0)) == [])
    check("_contour_detour: a stretch along the edge x = 5 (the rim) is no hit ⇒ []",
          T._contour_detour((5.0, 6.0), (5.0, -50.0), poly, (5.0, 0.0)) == [])
    wps = bake(START, GOAL_E, "loc-h", "hall")
    check("first four points (−2, −2), (0, 4.5), (0, 5.5), (5.5, 5.5)",
          prefix_is(wps, [START, (0, 4.5), (0, 5.5), (5.5, 5.5)]), str(wps))
    check("last point (50, 0)", bool(wps) and near(pts(wps)[-1], GOAL_E), str(wps))
    check("t_cum never falls", t_monotone(wps), str(wps))
    return wps


def d2_d8():
    print("[D2]/[D8] doors (0, 5) and (5, 0) — the one nearer the goal, no corner")
    world(loc_h([hall([DOOR_S, DOOR_E])]))
    wps = bake(START, GOAL_E, "loc-h", "hall")
    check("[D2] door (5, 0): points (4.5, 0), (5.5, 0) after the start",
          prefix_is(wps, [START, (4.5, 0), (5.5, 0)]), str(wps))
    check("[D8] no corner: exactly (−2, −2), (4.5, 0), (5.5, 0), (50, 0)",
          exactly(wps, [START, (4.5, 0), (5.5, 0), GOAL_E]), str(wps))


def d3_d5():
    print("[D3] open hall — route as before")
    world(loc_h([hall([DOOR_S], no_walls=True)]))
    wps = bake(START, GOAL_E, "loc-h", "hall")
    same_as_base("[D3]", wps, START, GOAL_E, "loc-h")
    like_pre_e7_by_hand("[D3]", wps, START, GOAL_E)

    print("[D4] hall without an outside door — route as before")
    world(loc_h([hall([])]))
    wps = bake(START, GOAL_E, "loc-h", "hall")
    same_as_base("[D4]", wps, START, GOAL_E, "loc-h")
    like_pre_e7_by_hand("[D4]", wps, START, GOAL_E)

    print("[D5] hall on level 1 (entry geometry pinned to [D1]) — route as before")
    world(loc_h())
    d1_geo = worldmap_payload.location_entry_geometry("loc-h")
    world(loc_h([hall([DOOR_S], level=1)]))
    with patch.object(worldmap_payload, "location_entry_geometry",
                      lambda lid: d1_geo if lid == "loc-h" else {"doors": [], "rooms": [], "contour": []}):
        wps = bake(START, GOAL_E, "loc-h", "hall")
        same_as_base("[D5]", wps, START, GOAL_E, "loc-h")
    like_pre_e7_by_hand("[D5]", wps, START, GOAL_E)


def d6():
    print("[D6] fenced plot, gate (0, 8): door, then the gate, no corner")
    world(loc("loc-g", [[-10, -10], [10, -10], [10, 8], [-10, 8]], [hall([DOOR_S])], sq(5),
              gates=[{"edge": 2, "at": 0.5, "width_m": 2.0}]))
    wps = bake(START, GOAL_E, "loc-g", "hall")
    check("(−2, −2), (0, 4.5), (0, 5.5), (0, 8), then the goal",
          prefix_is(wps, [START, (0, 4.5), (0, 5.5), (0, 8)])
          and len(pts(wps)) >= 5 and near(pts(wps)[-1], GOAL_E), str(wps))
    check("[D6] t_cum never falls", t_monotone(wps), str(wps))


D7_POINTS = [START, (0, 4.5), (0, 5.5), (5.5, 5.5), (5.5, -5.5), GOAL_S]


def d7(label="[D7]", outline=True):
    world(loc_p(outline=outline))
    wps = bake(START, GOAL_S, "loc-p", "hall")
    check(f"{label} waypoints (−2, −2), (0, 4.5), (0, 5.5), (5.5, 5.5), (5.5, −5.5), (2, −50)",
          exactly(wps, D7_POINTS), str(wps))
    got = pts(wps)
    k = next((i for i, p in enumerate(got) if near(p, (0, 5.5))), None)
    check(f"{label} no segment from (0, 5.5) on enters the open square (−5, 5)²",
          k is not None and not any(enters_open_square(a, b) for a, b in zip(got[k:], got[k + 1:])),
          str(got))
    check(f"{label} t_cum never falls", t_monotone(wps))


def stage2_checks(label, wps):
    got = pts(wps)
    check(f"{label} a route (not None)", bool(got), str(wps))
    check(f"{label} first three (−2, −2), (0, 4.5), (0, 5.5)",
          prefix_is(wps, [START, (0, 4.5), (0, 5.5)]), str(wps))
    check(f"{label} no corner point (|x| or |z| = 5.5) except (0, 5.5)",
          not any((abs(abs(p[0]) - 5.5) <= 0.01 or abs(abs(p[1]) - 5.5) <= 0.01)
                  and not near(p, (0, 5.5)) for p in got), str(got))
    check(f"{label} no point inside loc-n",
          not any(5.2 <= p[0] <= 8 and -8 <= p[1] <= -5.2 for p in got), str(got))
    check(f"{label} last point (2, −50)", bool(got) and near(got[-1], GOAL_S), str(got))


def d9():
    print("[D9a] a foreign location holds the corner, not the outer point ⇒ stage 2")
    world(loc_p(), loc("loc-n", sq(1.4), [], pos=(6.6, -6.6)))
    ctx = nav_grid.build_nav_context()
    check("[D9a] the rule itself: corner (5.5, −5.5) lies in loc-n, (0, 5.5) does not",
          T._corner_in_foreign_place([(5.5, 5.5), (5.5, -5.5)], (0.0, 5.5),
                                     WM.get_location_by_id("loc-p"), ctx))
    stage2_checks("[D9a]", bake(START, GOAL_S, "loc-p", "hall"))

    real_route = route_worker.route

    def blocking(*froms):
        def fake(start_xz, goal_xz, ctx=None, **kw):
            if any(near((float(start_xz[0]), float(start_xz[1])), f, 1e-6) for f in froms):
                return None
            return real_route(start_xz, goal_xz, ctx, **kw)
        return fake

    print("[D9b] every leg from (5.5, 5.5) unroutable ⇒ stage 2")
    world(loc_p())
    route_worker.memo_clear()
    with patch.object(route_worker, "route", blocking((5.5, 5.5))):
        stage2_checks("[D9b]", bake(START, GOAL_S, "loc-p", "hall"))

    print("[D9c] also every leg from (0, 5.5) ⇒ stage 3, the route before E7")
    route_worker.memo_clear()
    with patch.object(route_worker, "route", blocking((5.5, 5.5), (0.0, 5.5))):
        wps = bake(START, GOAL_S, "loc-p", "hall")
    like_pre_e7_by_hand("[D9c]", wps, START, GOAL_S)

    print("[D9d] an enclosing village loc-v holds corner AND outer point ⇒ full route")
    world(loc_h(), loc("loc-v", sq(100)))
    ctx = nav_grid.build_nav_context()
    check("[D9d] the rule itself: loc-v holds the outer point too ⇒ no foreign corner",
          not T._corner_in_foreign_place([(5.5, 5.5)], (0.0, 5.5),
                                         WM.get_location_by_id("loc-h"), ctx))
    wps = bake(START, GOAL_E, "loc-h", "hall")
    check("[D9d] first four points as [D1]",
          prefix_is(wps, [START, (0, 4.5), (0, 5.5), (5.5, 5.5)]), str(wps))
    check("[D9d] last point (50, 0)", bool(wps) and near(pts(wps)[-1], GOAL_E), str(wps))


def d11():
    print("[D11] walled annex outside the contour: round the annex outline")
    world(loc_p([hall([DOOR_S]), annex()]))
    start, goal = (7.5, 0.0), (7.0, -50.0)
    wps = bake(start, goal, "loc-p", "annex")
    check("waypoints (7.5, 0), (7.5, 1.5), (7.5, 2.5), (5.5, 2.5), (7, −50)",
          exactly(wps, [start, (7.5, 1.5), (7.5, 2.5), (5.5, 2.5), goal]), str(wps))
    check("[D11] t_cum never falls", t_monotone(wps), str(wps))


def d12():
    print("[D12] start_journey hands the start room to the route")
    from app.models.character import (get_character_profile, save_character_current_location,
                                      save_character_current_room, save_character_profile,
                                      set_character_pos, set_known_locations)
    world(loc_h(), loc("loc-t", sq(2), [], pos=(50.0, 0.0)))
    name = "Demo"
    save_character_profile(name, {"current_location": ""}, create_new=True)
    save_character_current_location(name, "loc-h")
    save_character_current_room(name, "hall")
    set_character_pos(name, START[0], START[1])
    set_known_locations(name, ["loc-h", "loc-t"])
    journey, reason = T.start_journey(name, "loc-t")
    check("journey started", journey is not None and reason == "", repr(reason))
    wps = (journey or {}).get("waypoints") or (get_character_profile(name).get("journey") or {}).get("waypoints")
    check("starts (−2, −2), (0, 4.5), (0, 5.5), (5.5, 5.5)",
          prefix_is(wps, [START, (0, 4.5), (0, 5.5), (5.5, 5.5)]), str(wps))
    check("ends at (48, −2)", bool(wps) and near(pts(wps)[-1], (48.0, -2.0)), str(wps))
    check("[D12] t_cum never falls", t_monotone(wps), str(wps))


def d13():
    print("[D13] stale start room: the point lies outside hall ⇒ no door route")
    world(loc_p())
    stale, goal = (8.0, 0.0), (50.0, 0.0)
    wps = bake(stale, goal, "loc-p", "hall")
    check("[D13] straight (8, 0) → (50, 0), no door point",
          exactly(wps, [stale, goal]), str(wps))
    like_pre_e7_by_hand("[D13]", wps, stale, goal)
    same_as_base("[D13]", wps, stale, goal, "loc-p")
    print("[D13b] start ON the hall wall line (5, 0) counts as inside (rim inclusive)")
    rim = (5.0, 0.0)
    wps = bake(rim, goal, "loc-p", "hall")
    check("[D13b] (5, 0), (0, 4.5), (0, 5.5), (5.5, 5.5), then (50, 0)",
          prefix_is(wps, [rim, (0, 4.5), (0, 5.5), (5.5, 5.5)])
          and near(pts(wps)[-1], goal), str(wps))
    check("[D13b] t_cum never falls", t_monotone(wps), str(wps))


def d14():
    real_route = route_worker.route

    def counting(fails):
        calls = []

        def fake(start_xz, goal_xz, ctx=None, **kw):
            a = (round(float(start_xz[0]), 6), round(float(start_xz[1]), 6))
            b = (round(float(goal_xz[0]), 6), round(float(goal_xz[1]), 6))
            calls.append((a, b))
            if fails(a, b):
                return None
            return real_route(start_xz, goal_xz, ctx, **kw)
        return fake, calls

    print("[D14a] unreachable goal behind a gate: gate → goal is searched once")
    world(loc("loc-g", [[-10, -10], [10, -10], [10, 8], [-10, 8]], [hall([DOOR_S])], sq(5),
              gates=[{"edge": 2, "at": 0.5, "width_m": 2.0}]))
    fake, calls = counting(lambda a, b: near(b, GOAL_E, 1e-6))
    route_worker.memo_clear()
    with patch.object(route_worker, "route", fake):
        wps = bake(START, GOAL_E, "loc-g", "hall")
    check("[D14a] no route", wps is None, str(wps))
    check("[D14a] exactly 4 searches (stage 2 only, stage 3 skipped)", len(calls) == 4, str(calls))
    check("[D14a] gate (0, 8) → goal searched once",
          sum(1 for a, b in calls if near(a, (0, 8), 1e-6) and near(b, GOAL_E, 1e-6)) == 1, str(calls))

    print("[D14b] a failed corner leg: stage 2 reuses the legs stage 1 searched")
    world(loc_p())
    fake, calls = counting(lambda a, b: near(a, (5.5, -5.5), 1e-6))
    route_worker.memo_clear()
    with patch.object(route_worker, "route", fake):
        wps = bake(START, GOAL_S, "loc-p", "hall")
    check("[D14b] exactly 6 searches (5 in stage 1, 1 new in stage 2)", len(calls) == 6, str(calls))
    check("[D14b] no leg searched twice", len(set(calls)) == len(calls), str(calls))
    stage2_checks("[D14b]", wps)


def main():
    d1()
    d2_d8()
    d3_d5()
    d6()
    print("[D7] door facing away from the goal: round the house")
    d7()
    d9()
    print("[D10] no drawn outline: round the start room's outline")
    d7("[D10]", outline=False)
    d11()
    d12()
    d13()
    d14()
    print()
    if FAILURES:
        print(f"FAIL — {len(FAILURES)} of {CHECKED} checks:")
        for label in FAILURES:
            print(f"  - {label}")
        sys.exit(1)
    print(f"OK — {CHECKED} checks")


if __name__ == "__main__":
    main()
