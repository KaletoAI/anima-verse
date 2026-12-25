#!/usr/bin/env python3
"""Smoke run for the weather in prompts BY PLACE: figures and pictures use the weather of the atmosphere zone they
are in (contract docs/schnittstellen-3d.md § A17d, "Prompts").

Usage:
    ./.venv/bin/python scripts/smoke_zone_weather_prompts.py

No server, no LLM, no image backend. The world is a temp directory, set up before anything of the app is imported.
The game clock is frozen on Y0001-D040T10:00: the shipped seasons have 30 days each, so day 40 is summer, which says
"hot, dry". The motion clock is set by hand.

The zone everywhere, unless a check says otherwise: S = (0,0) (100,0) (100,100) (0,100), blend 80, preset rain_night
(weather fixed, rain 0.5 -> the word "rain"). Its label is therefore "hot, rain", the world's "hot, dry".

[1] GameTime.atmosphere(at=...). The dominant zone decides, nothing is mixed. s(t) = t^2 (3 - 2t).
    (50,50)   inside, weight 1                                                     -> rain
    (139,50)  t = 39/80 = 0.4875: s = 0.23765625 * 2.025 = 0.48125, weight 0.51875 > 0.48125 of the world -> rain
    (141,50)  t = 41/80 = 0.5125: s = 0.26265625 * 1.975 = 0.51875, weight 0.48125 < 0.51875             -> dry
    None      -> the world, dry; a callable returning a point counts as that point, one returning None as None.
    Season.atmosphere takes the same keyword.
[2] Modes. World fixed rain, zone {weather {fixed, rain 0, wetness 0.7}}: inside dry and wet ->
    "hot, dry — wet streets after the rain", outside "hot, rain". World fixed rain, zone {weather {mode season}}:
    inside the calendar's dry, outside rain.
[3] character_point.
    Journey: stored at (300,50), walking (300,50) -> (-200,50), 500 m in 500 s, started at motion second 1000.
      At 1250 it is 250 m along: (50,50) -> rain. At 1161 it is at (139,50) -> rain, at 1159 at (141,50) -> dry.
      The stored point (300,50) is 200 m from S -> dry, so only the journey can give rain; the other way round, stored
      inside S and at 1000 on (300,50) -> dry.
    A party follower has no journey of its own: its stored point (the ticker writes its formation slot) counts.
    No journey: the stored point beats the location. No point: the location's pos_x / pos_z.
    An unplaced location and no point, no location at all, an unknown name, "" -> None -> dry, nothing raised.
    A read that fails -> None and ONE warning, however often it is asked.
[4] location_point: (pos_x, pos_z); None for None, {}, an unplaced and a half placed location, and for text.
[5] outdoor_conditions(True, at=(50,50)) = "outdoor conditions: morning, hot, rain"; indoors "" at any place.
[6] The callers, for real. A figure at (50,50) and one at (300,50): load_prompt_data, build_thought_context,
    the scene state of the chat prompt, the dressing context. The chat prompt overwrites the location ID in its profile
    with the location's NAME before it writes the weather line; the figure without a point in the placed location
    must still find its place. gallery_conditions of the location inside and of the unplaced one.
[7] Without zones no caller asks for a figure's point (counted; the same callers with a zone ask at least once each,
    or the count proves nothing) and every text says "hot, dry".
[8] Lint. AST scan of app/ and plugins/, symlinked packages included when they are there: every call of .atmosphere()
    and of outdoor_conditions, aliases included, passes at=. A bare reference (handed on, renamed by assignment) is
    reported too, because its call would escape the scan. Self-test on a source with 6 bad and 4 good uses.
"""
from __future__ import annotations

import ast
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterator, List, Tuple
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="smoke_zone_weather_"))
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
os.environ["STORAGE_DIR"] = str(TMP / "world")
os.environ["INSTANCE_DIR"] = str(TMP / "instance")
os.environ["ANIMATION_CLIPS_DIR"] = str(TMP / "clips")
os.environ["ANIMATION_RIG_FILE"] = str(TMP / "reference.fbx")

from app.core import paths  # noqa: E402
paths.init(TMP / "world")
paths.init_instance(TMP / "instance")
from app.core import config, db  # noqa: E402
config.load(paths.get_config_path())
db.init_schema()

import app.core.game_time as gt  # noqa: E402
import app.core.timeutils as timeutils  # noqa: E402

NOW = gt.GameTime.parse("Y0001-D040T10:00:00")
timeutils.game_time = lambda: NOW          # before any module takes the name over
MOTION = [1000.0]
timeutils.motion_time = lambda: MOTION[0]

DRY, RAIN = "hot, dry", "hot, rain"
S = [[0, 0], [100, 0], [100, 100], [0, 100]]
RAIN_ZONE = {"id": "zone-rain", "label": "Rain", "polygon": S, "blend_m": 80, "preset": "rain_night"}
WORLD_RAIN = {"weather": {"mode": "fixed", "rain": 0.5}}

CHECKED = 0
FAILURES: List[str] = []


def check(label: str, actual: Any, expected: Any) -> None:
    """Count and print one comparison."""
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f": {actual!r}, expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def set_world(settings: Any = None, *zones: dict) -> None:
    """The stored atmosphere of the temp world."""
    config._CONFIG["atmosphere"] = {"settings": settings or {}, "zones": list(zones)}


def label_at(at: Any = None) -> str:
    return NOW.atmosphere("en", at=at)["label"]


# ── [1] / [2] the weather at a point ──────────────────────────────────────

def test_point() -> None:
    set_world(None, RAIN_ZONE)
    for at, word in (((50, 50), "rain"), ((139, 50), "rain"), ((141, 50), "dry"), (None, "dry")):
        check(f"[1] {at}", NOW.atmosphere(at=at)["weather"], word)
    check("[1] label inside", label_at((50, 50)), RAIN)
    check("[1] a callable is asked", label_at(lambda: (50, 50)), RAIN)
    check("[1] a callable without an answer", label_at(lambda: None), DRY)
    season = gt.Season(key="x", name="X", days=1, temperature="cold", weather="dry")
    check("[1] Season.atmosphere", season.atmosphere(at=(50, 50))["label"], "cold, rain")


def test_modes() -> None:
    wet = {**RAIN_ZONE, "preset": "default", "weather": {"mode": "fixed", "rain": 0, "wetness": 0.7}}
    set_world(WORLD_RAIN, wet)
    check("[2] wet zone inside", label_at((50, 50)), "hot, dry — wet streets after the rain")
    check("[2] wet zone outside", label_at((300, 50)), RAIN)
    season = {k: v for k, v in RAIN_ZONE.items() if k != "preset"}
    set_world(WORLD_RAIN, {**season, "weather": {"mode": "season"}})
    check("[2] season zone inside", label_at((50, 50)), DRY)
    check("[2] season zone outside", label_at((300, 50)), RAIN)


# ── [3] / [4] where a figure and a place are ──────────────────────────────

def seed() -> None:
    """Locations: "Inside" at (50,50), "Nowhere" unplaced, both open air. Figures: see the calls."""
    from app.models import character as ch
    from app.models.world import upsert_location
    upsert_location({"id": "loc-in", "name": "Inside", "description": "a square", "indoor": "outdoor",
                     "pos_x": 50.0, "pos_z": 50.0, "rooms": []}, sync_world=False)
    upsert_location({"id": "loc-un", "name": "Nowhere", "description": "a yard", "indoor": "outdoor", "rooms": []},
                    sync_world=False)

    def figure(name: str, location: str = "", at: Any = None, **profile: Any) -> None:
        saved = ch.save_character_profile(
            name, {"character_name": name, "template": "human-default", "language": "en",
                   "current_location": location, **profile}, create_new=True)
        assert saved, f"{name} was not saved"
        ch._write_character_pos(name, *(at or (None, None)))

    trip = {"journey_id": "j", "target": "loc-in", "started_at_s": 1000.0,
            "waypoints": [[300.0, 50.0, 0.0], [-200.0, 50.0, 500.0]]}
    figure("Traveller", at=(300, 50), journey=trip, movement_target="loc-in")
    figure("Returner", at=(50, 50), journey=trip, movement_target="loc-in")
    figure("InZone", at=(50, 50))
    figure("OutZone", at=(300, 50))
    figure("Strayed", "loc-in", at=(300, 50))
    figure("Placed", "loc-in")
    figure("Unplaced", "loc-un")
    figure("Lost")


def test_character_point() -> None:
    from app.core import atmosphere_zones as az
    from app.models.character import get_character_profile
    set_world(None, RAIN_ZONE)

    def weather(name: str) -> str:
        return label_at(lambda: az.character_point(name))

    for second, point, label in ((1250.0, (50, 50), RAIN), (1161.0, (139, 50), RAIN), (1159.0, (141, 50), DRY)):
        MOTION[0] = second
        check(f"[3] journey at {second:g}", (az.character_point("Traveller"), weather("Traveller")), (point, label))
    MOTION[0] = 1250.0
    check("[3] journey, profile handed in",
          az.character_point("Traveller", get_character_profile("Traveller")), (50, 50))
    MOTION[0] = 1000.0
    check("[3] journey beats a stored point inside", weather("Returner"), DRY)
    for name, point, label in (("InZone", (50, 50), RAIN), ("OutZone", (300, 50), DRY), ("Strayed", (300, 50), DRY),
                               ("Placed", (50, 50), RAIN), ("Unplaced", None, DRY), ("Lost", None, DRY),
                               ("Nobody Known", None, DRY), ("", None, DRY)):
        check(f"[3] {name or 'no name'}", (az.character_point(name), weather(name)), (point, label))
    with patch("app.core.travel_engine.get_journey", side_effect=RuntimeError("boom")), \
            patch.object(az.logger, "warning") as warned:
        check("[3] a failing read", [az.character_point("InZone") for _ in range(3)], [None] * 3)
        check("[3] warned once", warned.call_count, 1)


def test_location_point() -> None:
    from app.core.atmosphere_zones import location_point
    from app.models.world import get_location_by_id
    check("[4] placed", location_point(get_location_by_id("loc-in")), (50, 50))
    check("[4] unplaced", location_point(get_location_by_id("loc-un")), None)
    for loc in (None, {}, {"pos_x": 5.0}, {"pos_x": "left", "pos_z": 1}):
        check(f"[4] {loc}", location_point(loc), None)


# ── [5] / [6] / [7] the prompts ───────────────────────────────────────────

def test_outdoor() -> None:
    from app.core.prompt_compose import outdoor_conditions
    set_world(None, RAIN_ZONE)
    check("[5] outdoors", outdoor_conditions(True, at=(50, 50)), f"outdoor conditions: morning, {RAIN}")
    check("[5] outdoors, far away", outdoor_conditions(True, at=(300, 50)), f"outdoor conditions: morning, {DRY}")
    check("[5] indoors", outdoor_conditions(False, at=(50, 50)), "")


def _weather_line(text: str) -> str:
    """What follows "Weather: " in a prompt text; every one of them, or the check would miss a second line."""
    return " / ".join(line.split("Weather: ", 1)[1].strip() for line in text.splitlines() if "Weather: " in line)


def prompt_labels(name: str) -> List[Tuple[str, Callable[[], str]]]:
    """The figure's prompts: (what, function giving the weather it states)."""
    from app.core import atmosphere_zones as az
    from app.core.chat_prompt import _build_chat_prompt
    from app.core.system_prompt_builder import load_prompt_data
    from app.core.thought_context import build_thought_context
    from app.skills.outfit_creation_skill import build_context_block
    return [
        ("load_prompt_data", lambda: load_prompt_data(name, set())["game_weather"]),
        ("thought context", lambda: build_thought_context(name)["game_weather"]),
        ("chat prompt", lambda: _weather_line(_build_chat_prompt(name, "", "", skip_partner=True).moment)),
        ("dressing", lambda: _weather_line(build_context_block(lang="en", at=lambda: az.character_point(name)))),
    ]


def test_callers() -> None:
    from app.core.location_gallery import gallery_conditions
    from app.models.world import get_location_by_id
    set_world(None, RAIN_ZONE)
    MOTION[0] = 1250.0
    for name, label in (("InZone", RAIN), ("OutZone", DRY), ("Traveller", RAIN), ("Placed", RAIN), ("Unplaced", DRY),
                        ("Lost", DRY)):
        for what, read in prompt_labels(name):
            check(f"[6] {what}, {name}", read(), label)
    for loc_id, label in (("loc-in", RAIN), ("loc-un", DRY)):
        check(f"[6] gallery, {loc_id}", gallery_conditions(get_location_by_id(loc_id), "", "location"),
              f"outdoor conditions: morning, {label}")


def test_no_zones() -> None:
    from app.core import atmosphere_zones as az
    for zones, asks in (([RAIN_ZONE], True), ([], False)):
        set_world(None, *zones)
        with patch.object(az, "character_point", return_value=None) as asked:
            for what, read in prompt_labels("InZone"):
                asked.reset_mock()
                check(f"[7] {what}, {len(zones)} zone(s)", (read(), asked.called), (DRY, asks))


# ── [8] lint ──────────────────────────────────────────────────────────────

#: (file, function) -> why its calls may leave the place out.
ALLOWED = {
    ("app/core/game_time.py", "to_dict"): "the clock display shows the world's weather",
}
FUNCTION = "outdoor_conditions"


def _uses(tree: ast.AST) -> Iterator[Tuple[int, str, str]]:
    """(line, enclosing function, what) of every use that names no place."""
    names = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
             for a in n.names if a.name == FUNCTION}

    def target(node: ast.AST) -> str:
        if isinstance(node, ast.Attribute) and node.attr in ("atmosphere", FUNCTION):
            return node.attr
        return FUNCTION if isinstance(node, ast.Name) and node.id in names and isinstance(node.ctx, ast.Load) else ""

    def visit(node: ast.AST, func: str) -> Iterator[Tuple[int, str, str]]:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            func = node.name
        what = target(node.func) if isinstance(node, ast.Call) else ""
        if what:
            place = next((k.value for k in node.keywords if k.arg == "at"), None)
            if place is None or (isinstance(place, ast.Constant) and place.value is None):
                yield node.lineno, func, f"{what}() without at="
        elif target(node):
            yield node.lineno, func, f"{target(node)} referred to without a call"
        for child in ast.iter_child_nodes(node):
            if not (what and child is node.func):
                yield from visit(child, func)
            elif isinstance(child, ast.Attribute):
                yield from visit(child.value, func)

    return visit(tree, "")


def _sources() -> Iterator[Path]:
    """The Python files of app/ and plugins/. Symlinked packages are followed; one whose target is missing (a checkout
    without the private packs) has nothing to scan."""
    seen = set()
    for top in ("app", "plugins"):
        for folder, dirs, files in os.walk(ROOT / top, followlinks=True):
            real = os.path.realpath(folder)
            if real in seen:
                dirs[:] = []
                continue
            seen.add(real)
            dirs[:] = [d for d in dirs if d not in ("__pycache__", "node_modules")]
            yield from (Path(folder) / f for f in files if f.endswith(".py") and (Path(folder) / f).is_file())


SELF_TEST = '''
from app.core.prompt_compose import outdoor_conditions as cond, compose
import app.core.prompt_compose as pc
def bad(now, x):
    now.atmosphere("en")["label"]
    cond(True)
    pc.outdoor_conditions(True)
    game_time().atmosphere(at=None)
    later = cond
    later2 = now.atmosphere
def good(now, p):
    now.atmosphere("en", at=p)
    cond(True, at=p)
    pc.outdoor_conditions(True, "en", at=lambda: p)
    x["atmosphere"], now.season_atmosphere()
'''


def test_lint() -> None:
    check("[8] self-test", [line for line, _, _ in _uses(ast.parse(SELF_TEST))], [5, 6, 7, 8, 9, 10])
    found, used, files = [], set(), 0
    for path in _sources():
        files += 1
        rel = path.relative_to(ROOT).as_posix()
        for line, func, what in _uses(ast.parse(path.read_text(encoding="utf-8"))):
            if (rel, func) in ALLOWED:
                used.add((rel, func))
            else:
                found.append(f"{rel}:{line} {func}: {what}")
    check("[8] the scan saw the code", files > 300, True)
    check("[8] every caller names its place", sorted(found), [])
    check("[8] no exception is left over", used, set(ALLOWED))


def main() -> int:
    seed()
    for test in (test_point, test_modes, test_character_point, test_location_point, test_outdoor, test_callers,
                 test_no_zones, test_lint):
        print(f"\n{test.__name__}")
        try:
            test()
        except Exception as e:  # noqa: BLE001 — the other sections still run
            check(f"{test.__name__} raised", f"{type(e).__name__}: {e}", "nothing")
    print(f"\n{CHECKED} checks, {len(FAILURES)} failed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
