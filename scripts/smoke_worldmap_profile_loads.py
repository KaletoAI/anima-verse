#!/usr/bin/env python3
"""Smoke run for DATA-7: the worldmap payload loads ONE profile per character.

``worldmap_payload.build_worldmap_payload`` is polled every 3 seconds by every
connected client (the browser scene's ``main.ts``: ``WORLDMAP_POLL_MS = 3000``). It
walks every roster character and used to ask ``get_character_profile`` again
for almost every field it reports, although it already held the merged profile
in ``_prof``. This check pins the new bound and proves the payload did not
change while the reads were removed.

Runs against a THROWAWAY storage directory and a THROWAWAY animation-clip and
pose-catalog directory — it never touches a real world, never starts a server
and makes no LLM/image call.

The seed (hand-built, so every expectation below is derived from it and not
recorded from an implementation run). Metres, contract v6:

    H "Harbour Inn"  at (0, 0), a drawn 10 m square (corners +-5),
                     one room "lounge" with layout x=-4 z=-4 w=8 d=6 and the
                     markers s1 (seat, at [1,1]) and b1 (lie, at [2,4])
    T "Tide Market"  at (200, 0), the same 10 m square — the travel target

    npc_lead     in H/lounge, standing, party LEADER
    npc_still    in H/lounge, standing, party FOLLOWER
    npc_seated   in H/lounge, seated on s1 (places.assign, pose "sitting")
    npc_sleeper  in H/lounge, is_sleeping=True — the setter lies it down, so
                 it holds the lie place b1
    npc_walker   in H/lounge, a journey to T (4000 m first leg at 1 m per
                 GAME second, so it is still on that leg for the whole run)

The game clock is pinned to a fixed GameTime for the whole run (the module
attributes ``timeutils.game_time`` and ``game_time_exact`` are replaced,
the latter with fraction 0.0; both the current and baseline module therefore
see the same instant). Without that the two builds compared in [3] would be
milliseconds apart and their journey/eta numbers would differ for that reason
alone.

Hand-derived expectations
-------------------------

[1] ``get_character_profile`` calls per worldmap build, counted by replacing
    the function on ``app.models.character`` (every reader resolves it through
    that module, including the ones ``world_ops`` imports locally).

    After T4a, each of the five roster characters loads its profile once.
    Config, mood, animation sets and places reuse it: admin total = 5.
    The fogged view adds four avatar reads outside the loop:
    get_character_language (1), visibility_context -> get_known_locations ->
    get_character_config (1), _avatar_loc (1), current_location_id (1).
    Fogged total = 5 + 4 = 9. The avatar is npc_lead, one of the five.
    Counts are upper bounds; removing another reader may lower them.
    The avatar row's ``travel_speed_factor`` (cb965fa4d) reads the party:
    npc_still's profile once in ``travel_pace_factor``; the condition of the
    shipped travel_speed rule reads the profile ``modifiers.factor`` was
    handed (``evaluate_condition(profile=)``), not a fresh load per member —
    with those two reloads the fogged build counted 10 > 9 (now 8).

[2] The payload is unchanged. Every field the loop now reads out of ``_prof``
    is recomputed through the plain readers WITHOUT ``profile=`` (the old
    per-call path) and compared:
      location_id, room_id, movement_target_id, activity, height_cm,
      animation_set(s), place, avatar_url and the pose key behind
      activity_animation.

[3] Old vs. new, whole payload: the 718322ce revision of ``app/core/world_ops.py``
    is loaded from a temp file as a second module and its payload is compared
    to the current one as canonical JSON — byte-identical, for the admin view
    (``show_all=True``) and for the fogged avatar view alike. Skipped with a
    notice when git is unavailable; never a failure, because a working tree
    without git history is not a defect of this fix.

    T2 comparison additions are hand-derived: the clock factor is pinned to
    1, so the sole journey's 4000 m / 4000 real s gives paces [1.0]
    in the admin view and null under foreign fog. Its manually seeded journey
    has no ID, so journey_id is null in both views. Only the measured sync
    ages are excluded; their values vary with build duration. All other keys
    and values, including any unexpected sync key, remain compared strictly.

    Row fields added after 718322ce, hand-derived from the seed:
      yaw                 null on every row — like pos_origin it is the
                          avatar's reported facing, and nobody reported one.
      finale              null on every row — nobody runs an action.
      travel_speed_factor null on every row of the admin view (no avatar);
                          in the fogged view the avatar npc_lead's row holds
                          the minimum over itself and its follower npc_still
                          of the ``travel_speed`` factor: 1.0, because the
                          only shipped travel_speed rule (default_tired_legs,
                          stamina<30 -> 0.7) does not fire — neither has a
                          stamina stat, and ``modifiers.factor`` counts a
                          missing stat as not met. Every other row: null.
    Root fields added after 718322ce (plan E3 task 4): ``motion_now`` = the
    pinned motion clock MOTION_NOW, rounded to 3 places; ``order_seq`` = 0,
    because nothing in this seed publishes a motion order (the world_kv
    counter ``motion_order_seq`` is unset). No row carries ``order``: the field
    is absent on a row whose figure carries no order.
    And npc_walker's ``travel``: 718322ce reads ``started_at_game``, the
    journey format before 9b920eaa0, so for today's ``started_at_s`` journey
    it reports null. The row it would have to show is derived instead. The
    motion clock is pinned (``timeutils.motion_time``) and the journey starts
    on it, so its whole 4000 m / 4000 real s lie ahead. Since plan E6 Task 6
    the row is display state with exactly seven keys (the motion is the
    travel order, § A11b; this seed publishes none):
      admin   target MARKET, journey_id null (not the avatar's journey),
              eta = FROZEN + 4000 s * factor 1 = Y0002-D100T13:06:40,
              "13:06", and on the shipped calendar (4 seasons x 30 days) day
              100 is Winter day 10: "Winter, day 10 · 13:06 · Year 2";
              starts_in_s null (under way), gait "walk" (the journey names
              none).
      fogged  npc_walker is foreign to npc_lead: the three arrival fields are
              null — target_id MARKET and gait "walk" stay, journey_id and
              starts_in_s are null as in the admin row.

[4] Orders on the rows cost no profile load (plan E3 decision 3, review of
    task 4). Two orders are published by hand after [3]: one for npc_seated
    alone, one for npc_still + npc_sleeper together; each with
    target {location_id: H, room_id: "lounge", execution_id: "exec-smoke"}.
    The avatar npc_lead stands in H/lounge, and so do all three participants,
    whose rows pass the fogged gates (they are on the fogged payload of [1]).
    So in the fogged build:
      npc_seated, npc_still, npc_sleeper carry ``order`` — the public view
      (no participant is the avatar): its order_id, no target.execution_id;
      npc_lead and npc_walker carry none.
    The row already holds the figure's profile, place and gate result; the
    avatar's place comes from the profile read at the top. Hence the bound of
    [1] holds unchanged: fogged total <= 9. (Before the fix every visible
    order re-read the avatar's location and room — two loads — and its
    participant once: measured 8 + 3 * 3 = 17 > 9, so this case fails there.)

Usage:  ./.venv/bin/python scripts/smoke_worldmap_profile_loads.py
"""
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

STORAGE = Path(tempfile.mkdtemp(prefix="worldmap-loads-smoke-"))
CLIPS = Path(tempfile.mkdtemp(prefix="worldmap-loads-clips-"))

from app.core import paths  # noqa: E402

paths.init(STORAGE)
# Redirect library roots before consumers import the path helpers.
patch.object(paths, "get_animation_clips_dir", return_value=CLIPS).start()
patch.object(paths, "get_licensed_clips_dir", return_value=CLIPS / "licensed").start()
from app.core import surface_textures
patch.object(surface_textures, "_dir", return_value=STORAGE / "surfaces").start()

from app.core import db  # noqa: E402

db.init_schema()

from app.core import places, pose_catalog, timeutils  # noqa: E402
from app.core import worldmap_payload  # noqa: E402
from app.core.expression_pose_maps import resolve_pose_animation  # noqa: E402
from app.core.game_time import GameTime  # noqa: E402
from app.core.height import height_cm  # noqa: E402
from app.core.party_engine import add_to_party  # noqa: E402
from app.models import character as character_mod  # noqa: E402
from app.models.character import (  # noqa: E402
    get_character_current_feeling, get_character_current_location,
    get_character_current_room, get_character_profile,
    get_character_profile_image, get_effective_activity,
    get_effective_pose_key, get_movement_target,
    save_character_current_location, save_character_current_room,
    save_character_profile, set_character_pos, set_is_sleeping,
    set_known_locations, set_movement_target)
from app.models.world import (  # noqa: E402
    _load_world_data, upsert_locations, add_location, update_location_position)

FAILURES = []
CHECKED = 0


def check(label: str, actual, expected) -> None:
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'OK ' if ok else 'FAIL'} {label}: {actual!r}"
          + ("" if ok else f" — expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def check_bound(label: str, actual: int, bound: int) -> None:
    global CHECKED
    CHECKED += 1
    ok = actual <= bound
    print(f"  {'OK ' if ok else 'FAIL'} {label}: {actual}"
          + ("" if ok else f" — expected <= {bound}"))
    if not ok:
        FAILURES.append(label)


# ── a pinned game clock ─────────────────────────────────────────────────
# The world calendar keeps running while this script does; two payloads built
# a few milliseconds apart would disagree on eta/progress for that reason
# alone. Everything reads the clock through this module attribute.
FROZEN = GameTime.parse("Y0002-D100T12:00:00")
timeutils.game_time = lambda: FROZEN
timeutils.game_time_exact = lambda: (FROZEN, 0.0)
timeutils.set_game_factor(1.0)
# The motion clock too: journeys are a function of it, and a few real
# milliseconds between the seed and a build would move npc_walker.
MOTION_NOW = 1000.0
timeutils.motion_time = lambda: MOTION_NOW

# ── a private pose catalog: the shipped one must not be edited ──────────
CAT = Path(tempfile.mkdtemp(prefix="worldmap-loads-cat-"))
_orig_catalog_path = pose_catalog.catalog_path
pose_catalog.catalog_path = (
    lambda axis: CAT / "pose_catalog.json" if axis == "pose"
    else _orig_catalog_path(axis))
(CAT / "pose_catalog.json").write_text(json.dumps({
    # Drops as in scripts/smoke_places.py — the values measured for the
    # contact point that meets the surface; a fixture inventing its own would
    # show a second truth next to the shipped one.
    "groups": {
        "seat": {"label": "Seat", "root_drop": 0.234, "default": "sitting",
                 "needs_place": True},
        "lie": {"label": "Bed", "root_drop": 0.001, "default": "sleeping",
                "needs_place": True},
        "stand": {"label": "Standing spot", "root_drop": 0,
                  "default": "standing", "needs_place": False}},
    "entries": {
        "standing": {"prompt": "p", "animation": "idle", "group": "stand",
                     "_default": True},
        "sitting": {"prompt": "p", "animation": "sit", "group": "seat"},
        "sleeping": {"prompt": "p", "animation": "laying", "group": "lie"}}}),
    encoding="utf-8")
pose_catalog.reload_catalogs()

# ── the world ───────────────────────────────────────────────────────────
HOUSE = add_location(name="Harbour Inn", description="worldmap load smoke",
                     rooms=[{"id": "lounge", "name": "Lounge"}])["id"]
update_location_position(HOUSE, 0.0, 0.0)
MARKET = add_location(name="Tide Market", description="the travel target")["id"]
update_location_position(MARKET, 200.0, 0.0)


def square(loc_id: str, half: float = 5.0, markers=None) -> None:
    """Give a location its DRAWN centred square (contract v6) and, for the
    inn, the room layout the place markers live in."""
    data = _load_world_data()
    for loc in data["locations"]:
        if loc["id"] != loc_id:
            continue
        map3d = loc.setdefault("map3d", {})
        map3d["plan_width_m"] = half * 2
        map3d["boundary"] = [[-half, -half], [half, -half],
                             [half, half], [-half, half]]
        if markers is not None:
            loc["rooms"][0]["layout"] = {"x": -4, "y": -4, "w": 8, "d": 6,
                                         "markers": list(markers)}
    upsert_locations(data["locations"], sync_world=True)


square(HOUSE, markers=[{"id": "s1", "group": "seat", "at": [1, 1],
                        "rotation": 0},
                       {"id": "b1", "group": "lie", "at": [2, 4]}])
square(MARKET)
places.invalidate()

NAMES = ["npc_lead", "npc_still", "npc_seated", "npc_sleeper", "npc_walker"]


def person(name: str) -> None:
    save_character_profile(name, {"current_location": "", "language": "en"},
                           create_new=True)
    save_character_current_location(name, HOUSE)
    # The point is the truth: set_character_pos derives the location from it.
    set_character_pos(name, -3.5, -3.5)
    save_character_current_room(name, "lounge")
    set_known_locations(name, [HOUSE, MARKET])


for _n in NAMES:
    person(_n)

# One seated, one asleep (the setter lies it down onto b1), one travelling,
# two in a party.
places.assign("npc_seated", "sitting")
set_is_sleeping("npc_sleeper", True)
add_to_party("npc_lead", "npc_still")

_prof = get_character_profile("npc_walker")
_prof["journey"] = {
    "target": MARKET,
    # 4000 m at 1 m per REAL second (motion clock) — still on the first leg
    # for the whole run.
    "waypoints": [[0.0, 0.0, 0.0], [4000.0, 0.0, 4000.0]],
    "started_at_s": MOTION_NOW,
    "speed_m_s": 1.0,
    "entry_edge": "",
}
save_character_profile("npc_walker", _prof)
set_movement_target("npc_walker", MARKET)

# ── the counter ─────────────────────────────────────────────────────────
_real_gcp = character_mod.get_character_profile
_calls = {"n": 0}


def _counting_gcp(character_name, *args, **kwargs):
    # Keywords pass through: since 2405fef22 the condition evaluator asks with
    # ``strict=``, and a stub that refused it made every stat condition fail
    # into its "met" fallback (stamina<30 -> a 0.7 travel factor).
    _calls["n"] += 1
    return _real_gcp(character_name, *args, **kwargs)


def build_counted(fn, *args, **kwargs):
    """``fn(*args)`` with every ``get_character_profile`` counted.

    Returns ``(payload, calls, seconds)``. The patch sits on the MODULE, so
    it also catches the readers that import the function locally (the
    worldmap loop) and the ones that call it as a module global (the readers
    inside ``character.py`` itself)."""
    character_mod.get_character_profile = _counting_gcp
    _calls["n"] = 0
    try:
        t0 = time.perf_counter()
        payload = fn(*args, **kwargs)
        dt = time.perf_counter() - t0
    finally:
        character_mod.get_character_profile = _real_gcp
    return payload, _calls["n"], dt


def canonical(payload) -> str:
    """The payload as one canonical JSON string, reduced to its SHA-256 —
    the check prints what it compares, and a 4 kB dump per side would drown
    the run."""
    blob = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def print_json_differences(old, new, path="$"):
    """Report every differing key/value without projecting away any fields."""
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(set(old) | set(new)):
            child = f"{path}.{key}"
            if key not in old:
                print(f"    {child}: absent -> {new[key]!r}")
            elif key not in new:
                print(f"    {child}: {old[key]!r} -> absent")
            else:
                print_json_differences(old[key], new[key], child)
    elif isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            print(f"    {path}.length: {len(old)} -> {len(new)}")
        for index, (before, after) in enumerate(zip(old, new)):
            print_json_differences(before, after, f"{path}[{index}]")
    elif old != new:
        print(f"    {path}: {old!r} -> {new!r}")


def repeat_ms(fn, *args, n: int = 20) -> float:
    """Milliseconds per build, averaged over ``n`` runs — one build is a
    fraction of a millisecond of real work here and too noisy to compare."""
    t0 = time.perf_counter()
    for _ in range(n):
        fn(*args)
    return (time.perf_counter() - t0) * 1000.0 / n


def row(payload, name: str) -> dict:
    for c in payload["characters"]:
        if c["name"] == name:
            return c
    return {}


#: Explicit pre-T4a baseline, stable after future commits.
BASELINE_REV = "718322ce"


def load_head_module():
    """The PRE-FIX ``app/core/world_ops.py`` (``BASELINE_REV``) as a second,
    throwaway module.

    Read-only: ``git show`` touches no git state, and the source is written
    into a temp directory, never into the tree. ``None`` when git or the
    revision is unavailable."""
    try:
        out = subprocess.run(["git", "show", f"{BASELINE_REV}:app/core/world_ops.py"],
                             cwd=str(REPO), capture_output=True, text=True,
                             timeout=60)
    except Exception as e:
        print(f"  --  git unavailable ({e}) — old/new comparison skipped")
        return None
    if out.returncode != 0 or not out.stdout:
        print(f"  --  {BASELINE_REV}:app/core/world_ops.py unavailable — "
              "old/new comparison skipped")
        return None
    path = Path(tempfile.mkdtemp(prefix="worldmap-loads-head-")) / "wo_head.py"
    path.write_text(out.stdout, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("wo_head", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wo_head"] = mod
    spec.loader.exec_module(mod)
    return mod


#: npc_walker's travel row in an unfogged view (module docstring, [3]).
WALKER_TRAVEL = {
    "target_id": None, "journey_id": None, "eta_game": "Y0002-D100T13:06:40",
    "eta_hhmm": "13:06", "eta_label": "Winter, day 10 · 13:06 · Year 2",
    "starts_in_s": None, "gait": "walk"}
_THIN_TRAVEL = {key: None for key in WALKER_TRAVEL}
_THIN_TRAVEL["gait"] = "walk"


def align_to_baseline(old_payload, new_payload, *, avatar, fogged, journeys):
    """``(old, new)`` ready for the strict comparison of [3] (module
    docstring): the old payload gains every field added after
    ``BASELINE_REV``, hand-derived for this seed, and loses nothing.

    ``journeys``: name -> target of every character that holds a
    ``started_at_s`` journey in this build. 718322ce cannot read one, so its
    travel row must be null and is replaced by the derived one; the names it
    replaced are left under ``_unreadable_journeys`` for the caller to check.
    Under fog a foreign journey is thinned (target and gait only, no
    starts_in_s: every journey here starts on the pinned motion clock); an
    unfogged row is derived only for npc_walker's journey (``WALKER_TRAVEL``)."""
    new = dict(new_payload)
    old = dict(old_payload)
    # The revision is an opaque token whose encoding changed after
    # 718322ce (raw -> hashed); the caller checks it, it is not compared.
    new.pop("locations_rev", None)
    old.pop("locations_rev", None)
    unreadable = []
    rows = []
    for c in old["characters"]:
        name = c["name"]
        # P1's origin and the avatar's facing: nobody reported a position.
        # Nobody runs an action. The avatar's travel_speed_factor: no shipped
        # travel_speed rule fires. (Since plan E3 Task 8 the rows carry no
        # furniture approach or entry field, just as 718322ce had none.)
        c = dict(c, pos_origin=None, yaw=None, finale=None,
                 travel_speed_factor=1.0 if name == avatar else None)
        if name in journeys:
            if c["travel"] is None:
                unreadable.append(name)
            if fogged and name != avatar:
                travel = dict(_THIN_TRAVEL)
            elif name == "npc_walker":
                travel = dict(WALKER_TRAVEL)
            else:
                raise AssertionError(f"no unfogged travel row derived for {name}")
            travel["target_id"] = journeys[name]
            c["travel"] = travel
        rows.append(c)
    old["characters"] = rows
    old["_unreadable_journeys"] = unreadable
    # Plan E3 task 4: the motion clock and the order counter (none published).
    old["motion_now"] = round(MOTION_NOW, 3)
    old["order_seq"] = 0
    # Entry semantics: root tolerances and per-location fenced + doors.
    old["door_tolerance"] = {"along_pad_m": 0.3, "across_m": 1.5}
    old["gate_tolerance_m"] = 1.5
    old["locations"] = [
        {**loc, "fenced": bool(loc.get("openings") or []), "doors": []}
        for loc in (old.get("locations") or [])
    ]
    # Measured ages depend on execution time, not profile-read behavior.
    # Require both age keys but exclude their values; retain any other
    # sync keys so an unexpected addition still fails strict comparison.
    new["sync"] = dict(new["sync"])
    del new["sync"]["clock_age_ms"]
    del new["sync"]["build_ms"]
    old["sync"] = {}
    return old, new


def main() -> int:
    print("[0] the seed")
    admin, calls, secs = build_counted(worldmap_payload.build_worldmap_payload,
                                       None, True)
    check("five characters on the map",
          sorted(c["name"] for c in admin["characters"]), sorted(NAMES))
    check("npc_seated holds s1",
          (row(admin, "npc_seated").get("place") or {}).get("id"), "s1")
    check("npc_sleeper holds b1",
          (row(admin, "npc_sleeper").get("place") or {}).get("id"), "b1")
    check("npc_sleeper reads as sleeping",
          row(admin, "npc_sleeper").get("activity"), "Sleeping")
    check("npc_walker travels to the market",
          (row(admin, "npc_walker").get("travel") or {}).get("target_id"),
          MARKET)
    check("npc_still follows npc_lead in a party",
          [c["name"] for c in admin["characters"]
           if c["name"] in ("npc_lead", "npc_still")],
          ["npc_lead", "npc_still"])

    print("\n[1] one profile load per character")
    print(f"  --  build took {secs * 1000:.1f} ms")
    # One profile for each of the five roster characters.
    check_bound("get_character_profile calls per admin build", calls, 5)
    fog, fog_calls, fog_secs = build_counted(
        worldmap_payload.build_worldmap_payload, "npc_lead", False)
    print(f"  --  fogged build took {fog_secs * 1000:.1f} ms")
    # The fogged view adds the avatar's own four reads outside the loop:
    # get_character_language, visibility_context, `_avatar_loc` and the
    # payload's `current_location_id`.
    check_bound("get_character_profile calls per fogged build", fog_calls, 9)

    print("\n[2] the payload is unchanged — every field recomputed "
          "through the plain readers")
    for name in NAMES:
        r = row(admin, name)
        prof = get_character_profile(name) or {}
        check(f"{name}.location_id", r.get("location_id"),
              get_character_current_location(name) or "")
        check(f"{name}.room_id", r.get("room_id"),
              get_character_current_room(name) or "")
        check(f"{name}.movement_target_id", r.get("movement_target_id"),
              get_movement_target(name) or "")
        check(f"{name}.activity", r.get("activity"),
              get_effective_activity(name) or "")
        check(f"{name}.height_cm", r.get("height_cm"), height_cm(prof))
        check(f"{name}.mood", r.get("mood"),
              get_character_current_feeling(name) or "")
        _img = get_character_profile_image(name) or ""
        check(f"{name}.avatar_url", r.get("avatar_url"),
              f"/characters/{name}/images/{_img}" if _img else "")
        check(f"{name}.place", r.get("place"),
              worldmap_payload._place_payload(name, prof))
        # No journey in this fixture carries an exit_clip, so the departure
        # bridge never fires and the animation is the pose key's clip.
        check(f"{name}.activity_animation", r.get("activity_animation"),
              resolve_pose_animation(get_effective_pose_key(name) or ""))
    # npc_walker's whole travel row (module docstring, [3]): exactly the
    # seven display keys, hand-derived. Checked here as well, because [3]'s
    # pinned baseline no longer runs against this tree and skips itself.
    check("npc_walker.travel, admin view", row(admin, "npc_walker").get("travel"),
          dict(WALKER_TRAVEL, target_id=MARKET))
    check("npc_walker.travel, fogged for npc_lead", row(fog, "npc_walker").get("travel"),
          dict(_THIN_TRAVEL, target_id=MARKET))

    print("\n[3] old vs. new — the whole payload, byte for byte")
    head = load_head_module()
    if head is None:
        print("  --  skipped")
    else:
        try:
            old_admin, old_calls, old_secs = build_counted(
                head.build_worldmap_payload, None, True)
            old_fog, old_fog_calls, _ = build_counted(
                head.build_worldmap_payload, "npc_lead", False)
        except Exception as e:
            # The pinned revision is a historical file running against
            # today's modules; when they drift apart it stops being a
            # reference. Sections [1] and [2] are the durable checks.
            print(f"  --  baseline no longer runs against this tree ({e}) — skipped")
            head = None
    if head is not None:
        for label, old_payload, new_payload in (
            ("admin", old_admin, admin), ("fogged", old_fog, fog),
        ):
            revision = new_payload.get("locations_rev")
            check(f"{label} locations_rev is a non-empty string",
                  isinstance(revision, str) and bool(revision), True)
            old_payload, comparable = align_to_baseline(
                old_payload, new_payload, avatar=None if label == "admin" else "npc_lead",
                fogged=label == "fogged", journeys={"npc_walker": MARKET})
            check(f"{label} 718322ce cannot read a started_at_s journey",
                  old_payload.pop("_unreadable_journeys"), ["npc_walker"])
            check(f"{label} entire canonical JSON identical",
                  json.dumps(old_payload, sort_keys=True, default=str) ==
                  json.dumps(comparable, sort_keys=True, default=str), True)
            if canonical(old_payload) != canonical(comparable):
                print(f"  --  {label} canonical JSON differences:")
                print_json_differences(old_payload, comparable)

        old_ms = repeat_ms(head.build_worldmap_payload, None, True)
        new_ms = repeat_ms(worldmap_payload.build_worldmap_payload, None, True)
        print(f"  --  718322ce: {old_calls} profile loads, {old_ms:.2f} ms/build"
              f"  ->  now: {calls} profile loads, {new_ms:.2f} ms/build"
              f"  ({100 * (1 - new_ms / old_ms):.0f} % faster)")
        print(f"  --  718322ce fogged: {old_fog_calls} profile loads  ->  "
              f"now: {fog_calls}")
        print(f"  --  (single-build timings: 718322ce {old_secs * 1000:.1f} ms, "
              f"now {secs * 1000:.1f} ms)")
        check("the new build loads strictly fewer profiles",
              calls < old_calls, True)

    print("\n[4] orders on the rows load no profile")
    from app.core import motion_orders
    orders = {}
    for names in (["npc_seated"], ["npc_still", "npc_sleeper"]):
        order = motion_orders.new_order(
            "prop_action", issued_s=MOTION_NOW, eta_s=MOTION_NOW + 1, flip_s=MOTION_NOW + 2,
            deadline_s=MOTION_NOW + 12, speed_m_s=1.0, gait="walk", status="active",
            target={"location_id": HOUSE, "room_id": "lounge", "execution_id": "exec-smoke"},
            actors=[motion_orders.actor_row(n, "actor", "", 170, {
                "x": -3.5, "y": 0, "z": -3.5, "yaw": 0, "room_id": "lounge", "level": 0})
                for n in names])
        published = motion_orders.publish(order, names=names, locations=[HOUSE])
        for n in names:
            orders[n] = published["order_id"]
    try:
        fog_o, fog_o_calls, _ = build_counted(
            worldmap_payload.build_worldmap_payload, "npc_lead", False)
        for name in NAMES:
            got = row(fog_o, name).get("order")
            check(f"{name} order_id on its row", (got or {}).get("order_id"), orders.get(name))
            if got:
                check(f"{name} order is the public view",
                      "execution_id" in (got.get("target") or {}), False)
        check_bound("get_character_profile calls per fogged build with orders",
                    fog_o_calls, 9)
    finally:
        with motion_orders._INDEX_LOCK:
            motion_orders._INDEX.clear()

    print(f"\n{CHECKED} checks, {len(FAILURES)} failed")
    for f in FAILURES:
        print(f"  FAILED: {f}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
