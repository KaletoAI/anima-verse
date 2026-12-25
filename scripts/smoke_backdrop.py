#!/usr/bin/env python3
"""Smoke run for the FAR BACKDROP — sections, arcs with their seam, payload, migration, saving
(contract § A17, § A17c).

No server, no real world: a temp storage dir, and ``config._CONFIG`` is read directly. What it
verifies is the SERVER half — the renderer half (the ridge profile) is checked in
``native/tests/Derivations/backdrop_math.md``.

THE COMPASS, hand-derived. Degrees are this contract's figure compass
(§ A1.8): 0 = South, 90 = East, 180 = North, 270 = West, i.e. a ground
direction of ``(x, z) = (sin a, cos a)`` with x growing east and z growing
south. Check all eight segment centres against that formula:

    a =   0 -> (0, 1)   = +z = SOUTH
    a =  90 -> (1, 0)   = +x = EAST
    a = 180 -> (0, −1)  = NORTH
    a = 270 -> (−1, 0)  = WEST

so the eight segment centres are S 0, SE 45, E 90, NE 135, N 180, NW 225,
W 270, SW 315 — every diagonal lies halfway between its two cardinals
(NE is halfway from N 180 to E 90 = 135, and (sin 135, cos 135) =
(+0.707, −0.707) really is east-and-north).

Each segment covers 45° CENTRED on its direction, i.e. ±22.5°, and adjacent
selected segments merge. An arc never wraps: ``start`` lies in [0, 360) and
``end`` may run past 360, so a renderer sweeps increasing degrees and needs no
wrap case. Hand-derived expectations:

    N          -> N is centred at 180        -> [[157.5, 202.5]]
    N, S       -> N as above; S is centred at 0, and 0 − 22.5 = −22.5
                  normalises to 337.5, so the arc runs 337.5 → 382.5
                  -> [[157.5, 202.5], [337.5, 382.5]]  (sorted by start)
    N, NE, NW  -> NE 135, N 180, NW 225 are three neighbours in a row, so
                  ONE arc from 135 − 22.5 = 112.5 to 225 + 22.5 = 247.5
                  -> [[112.5, 247.5]]
    full ring  -> all eight and none at all are the single arc [[0, 360]]

THE SEAM, hand-derived. The client tapers an arc end to 0 over 12°. Two touching sections run 6°
over their border each, so 6 / 12 = half the height stands there from both sides.

    E | N, NE, NW    border at 90 + 22.5 = 112.5. E: 67.5 → 112.5 + 6 = 118.5; its other end
                     looks at the empty SE and stays. N…: 112.5 − 6 = 106.5 → 247.5 (W empty).
    S | SE           border at 22.5. S: 337.5 → 382.5 + 6 = 388.5. SE: 22.5 − 6 = 16.5 → 67.5.
    the ring in two  NW, N, NE, E = 67.5 → 247.5, both ends touch: 61.5 → 253.5.
                     W, SW, S, SE = 247.5 → 427.5: 241.5 → 433.5.
    S | the other 7  SE … SW = 22.5 → 337.5: 16.5 → 343.5 (span 327 < 360); S: 331.5 → 388.5.
    N, NE, NW | S, SE, SW   E and W are free, nothing touches: 112.5 → 247.5 and 292.5 → 427.5,
                     exactly as each would stand alone.

  [1] the compass itself, against the direction formula.
  [2] the arc resolution, the table above.
  [3] the RED COUNTER-PROBE: a mirrored degree convention (the other common one, 0 = North growing
      clockwise) must FAIL against the same table — otherwise it would pass under either reading.
  [4] the seam table.
  [5] the strict check: every range at its limits and one step outside, unknown words and keys, a
      direction in two sections, tower_min_m > height_m − 10 (120: 110 passes, 111 does not; the
      default 30 counts too: height 40 passes, 39 does not; mountains have no towers), "all around"
      beside another section, nine sections, switched on without one. Every message names the section.
  [6] the payload: off / no section -> no key; one -> ``backdrop``; several -> ``backdrops`` in the order of
      the first direction (S 0 before E 2 before N 4), no ``backdrop``. An unusable section falls away
      with ONE warning; when one is left it is the single one again, without a seam. The worldmap
      payload carries the key where ``backdrop`` always stood and is otherwise unchanged.
  [7] the migration of the nine flat settings: for a table of stored worlds, junk included, the block
      after it is BYTE-EQUAL (json.dumps) to the one the module of commit a2c018552 makes of the
      flat settings. Nothing set -> nothing written; a stored list is never overwritten; switched off
      keeps the dials; the second run changes nothing. Then the same through config files on disk.
  [8] saving: the Setup save (config_admin.save_layer) and set_world_values refuse what [5] refuses.

Usage:  ./.venv/bin/python scripts/smoke_backdrop.py
"""
import atexit
import contextlib
import copy
import json
import logging
import math
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import paths  # noqa: E402

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_backdrop_"))
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)
paths.init(STORAGE)

from app.core import backdrop, config, config_admin, config_scope, db  # noqa: E402
from app.core.backdrop_migration import FLAT_KEYS, migrate  # noqa: E402
from app.core.config_schema import SECTIONS  # noqa: E402
from app.core.worldmap_payload import build_worldmap_payload  # noqa: E402

BASE_COMMIT = "a2c018552"

FAILURES = []
CHECKED = 0


def check(label, actual, expected):
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'✓' if ok else '✗'} {label}: {actual!r}"
          + ("" if ok else f" — expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def check_true(label, cond, detail=""):
    global CHECKED
    CHECKED += 1
    ok = bool(cond)
    print(f"  {'✓' if ok else '✗'} {label}" + (f": {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def near(label, actual, expected, tol=1e-9):
    check_true(f"{label} = {expected}", abs(actual - expected) <= tol,
               f"{actual}")


def direction(deg):
    """The ground direction of a compass degree, INDEPENDENTLY written down
    (§ B5a: the smoke never trusts the source it verifies): x east, z south."""
    rad = math.radians(deg)
    return round(math.sin(rad), 6), round(math.cos(rad), 6)


@contextlib.contextmanager
def captured_warnings():
    """Collect the module's WARNING lines while the block runs — the log is
    the deliverable here, so it is read rather than assumed."""
    said = []

    class _Sink(logging.Handler):
        def emit(self, record):
            if record.levelno >= logging.WARNING:
                said.append(record.getMessage())

    sink = _Sink()
    logger = logging.getLogger("backdrop")
    logger.addHandler(sink)
    try:
        yield said
    finally:
        logger.removeHandler(sink)


def error_of(fn, *args):
    try:
        fn(*args)
    except ValueError as e:
        return str(e)
    return ""


def payload_of(game):
    """The payload keys of a stored ``game`` section."""
    config._CONFIG["game"] = copy.deepcopy(game)
    return backdrop.get_payload()


def on(*sections):
    return {"backdrop_enabled": True, "backdrop_sections": list(sections)}


def module_of_the_base_commit():
    """backdrop.py as it stood before the sections, reading the same config."""
    source = subprocess.run(["git", "show", f"{BASE_COMMIT}:app/core/backdrop.py"], cwd=ROOT,
                            capture_output=True, text=True, check=True).stdout
    module = types.ModuleType("backdrop_of_the_base_commit")
    exec(compile(source, "backdrop@base", "exec"), module.__dict__)  # noqa: S102 — our own source at a pinned commit
    return module


NORTH = {"arcs": ["N", "NE", "NW"], "style": "mountains", "height_m": 200, "seed": 7}
SOUTH = {"arcs": ["S", "SE", "SW"], "style": "skyline", "height_m": 150, "tower_min_m": 40}

#: Stored worlds of before (the ``backdrop_`` prefix left out).
FLAT_WORLDS = {
    "only switched on": {"enabled": True},
    "a number as the switch": {"enabled": 1, "seed": 3},
    "demo world": {"enabled": True, "height_m": 60.0, "seed": 7},
    "directions": {"enabled": True, "arc": "N,NE,NW", "height_m": 200},
    "directions, untidy": {"enabled": True, "arc": " n , ne,NE "},
    "one word unknown": {"enabled": True, "arc": "N,banana"},
    "all words unknown": {"enabled": True, "arc": "north"},
    "all eight": {"enabled": True, "arc": "N,NE,E,SE,S,SW,W,NW"},
    "crossing 0": {"enabled": True, "arc": "SE,S,SW"},
    "skyline, defaults": {"enabled": True, "style": "skyline"},
    "skyline, all dials": {"enabled": True, "style": "skyline", "arc": "S", "height_m": 160, "seed": 9,
                           "tower_min_m": 40, "density": 0.8, "palette": "#FF0000, #00ff00",
                           "air_traffic": 3, "air_traffic_density": 0.7},
    "skyline, lowest tower too high": {"enabled": True, "style": "skyline", "tower_min_m": 115},
    "skyline, default tower too high": {"enabled": True, "style": "skyline", "height_m": 25},
    "skyline, out of range": {"enabled": True, "style": " SKYLINE ", "height_m": 999, "tower_min_m": 2,
                              "density": 7, "air_traffic": 40, "air_traffic_density": 0.001, "seed": -1},
    "junk everywhere": {"enabled": True, "style": "skyline", "height_m": "high", "seed": 2.5, "tower_min_m": True,
                        "density": "x", "palette": "pink", "air_traffic": 1.5, "air_traffic_density": -1},
    "numbers as text": {"enabled": True, "style": "skyline", "height_m": "90", "seed": "12", "density": "0.5"},
    "empty values": {"enabled": True, "style": "", "arc": None, "height_m": None, "seed": None, "palette": ""},
    "unknown style": {"enabled": True, "style": "canyon", "seed": 4294967296},
    "off, dials kept": {"enabled": False, "style": "skyline", "arc": "S"},
    "no switch, dials kept": {"height_m": 80},
    "the switch as text": {"enabled": "yes", "height_m": 80},
}


def main() -> int:
    print("\n[1] the compass — 0 = South, 90 = East, 180 = North, 270 = West")
    check("0° points south (+z)", direction(0), (0.0, 1.0))
    check("90° points east (+x)", direction(90), (1.0, 0.0))
    check("180° points north (−z)", direction(180), (0.0, -1.0))
    check("270° points west (−x)", direction(270), (-1.0, 0.0))
    # Every one of the eight centres against its NAME, by the sign pattern of
    # the direction: a word contains "N" exactly when the direction runs north
    # (z < 0), "E" exactly when it runs east (x > 0), and a cardinal has a zero
    # on the axis it does not use. That pins SE, NW and SW as well, which a
    # check of the four cardinals alone would leave to trust.
    for i, word in enumerate(backdrop.SEGMENTS):
        dx, dz = direction(i * 45)
        expect_north = "N" in word
        expect_south = "S" in word
        expect_east = "E" in word
        expect_west = "W" in word
        check_true(f"{word} at {i * 45}° points where its name says",
                   (dz < 0) == expect_north and (dz > 0) == expect_south
                   and (dx > 0) == expect_east and (dx < 0) == expect_west,
                   f"({dx}, {dz})")
    check("the segment order walks the ring in 45° steps",
          backdrop.SEGMENTS,
          ("S", "SE", "E", "NE", "N", "NW", "W", "SW"))
    near("one segment is 45° wide", backdrop._SEGMENT_DEG, 45.0)

    print("\n[2] resolve_arcs — the hand-derived table")
    for words, expected in (
            (["N"], [[157.5, 202.5]]),
            (["N", "S"], [[157.5, 202.5], [337.5, 382.5]]),
            (["S", "N"], [[157.5, 202.5], [337.5, 382.5]]),
            (["N", "NE", "NW"], [[112.5, 247.5]]),
            (["N", "NE", "E", "SE", "S", "SW", "W", "NW"], [[0.0, 360.0]]),
            ([], [[0.0, 360.0]]),
            (["SE", "S", "SW"], [[292.5, 427.5]])):
        check(f"{words}", backdrop.resolve_arcs(words), expected)

    print("\n[3] RED COUNTER-PROBE — the mirrored convention must fail")

    def mirrored(word):
        """The OTHER common compass: 0 = North, growing clockwise (N 0, E 90,
        S 180, W 270). The table above must not survive it."""
        centres = {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180,
                   "SW": 225, "W": 270, "NW": 315}
        start = (centres[word] - 22.5) % 360.0
        return [[start, start + 45.0]]

    check("mirrored, \"N\" would be [[337.5, 382.5]]", mirrored("N"),
          [[337.5, 382.5]])
    check_true("...which is NOT what resolve_arcs answers",
               mirrored("N") != backdrop.resolve_arcs(["N"]))
    check_true("...and mirrored \"S\" is not ours either",
               mirrored("S") != backdrop.resolve_arcs(["S"]))
    check("our \"S\" is the one that runs past 360",
          backdrop.resolve_arcs(["S"]), [[337.5, 382.5]])
    # The two conventions disagree by 180° on the N/S axis and AGREE on the
    # E/W one (east is 90 either way) — which is exactly why the table above
    # leans on N and S: they are the only cases that can tell them apart.
    check_true("N and S are 180° apart between the two conventions",
               all(abs(((mirrored(w)[0][0] - backdrop.resolve_arcs([w])[0][0])
                        % 360.0) - 180.0) < 1e-9 for w in ("N", "S")))
    check_true("...while E and W coincide, so they prove nothing",
               all(mirrored(w) == backdrop.resolve_arcs([w])
                   for w in ("E", "W")))

    print("\n[4] the seam — touching sections run 6° over their border")
    north, south = ["NW", "N", "NE", "E"], ["W", "SW", "S", "SE"]
    seven = [w for w in backdrop.SEGMENTS if w != "S"]
    for words, others, expected in (
            (["E"], ["N", "NE", "NW"], [[67.5, 118.5]]),
            (["N", "NE", "NW"], ["E"], [[106.5, 247.5]]),
            (["S"], ["SE"], [[337.5, 388.5]]),
            (["SE"], ["S"], [[16.5, 67.5]]),
            (north, south, [[61.5, 253.5]]),
            (south, north, [[241.5, 433.5]]),
            (seven, ["S"], [[16.5, 343.5]]),
            (["S"], seven, [[331.5, 388.5]]),
            (["N", "NE", "NW"], ["S", "SE", "SW"], [[112.5, 247.5]]),
            (["S", "SE", "SW"], ["N", "NE", "NW"], [[292.5, 427.5]]),
            (["N", "S"], ["NE"], [[151.5, 202.5], [337.5, 382.5]])):
        check(f"{','.join(words)} beside {','.join(others)}", backdrop.resolve_arcs(words, others), expected)
    near("half the client's 12° taper at the border", (118.5 - 112.5) / 12, 0.5)

    print("\n[5] the strict check")

    def refusal(*sections):
        return error_of(backdrop.validate_settings, {"backdrop_sections": list(sections)})

    for key, low, high, under, over in (("height_m", 20, 300, 19.9, 300.1), ("seed", 0, 4294967295, -1, 4294967296),
                                        ("tower_min_m", 10, 290, 9.9, 290.1), ("density", 0.05, 1, 0.04, 1.01),
                                        ("air_traffic", 0, 6, -1, 7), ("air_traffic_density", 0.05, 1, 0.04, 1.01)):
        for good in (low, high):
            check(f"{key} {good}", refusal({key: good}), "")
        for bad in (under, over, True, "20", None, float("nan")):
            text = refusal({"arcs": ["N"]}, {"arcs": ["S"], key: bad})
            check_true(f"{key} {bad!r} refused", text.startswith(f"section 2 (S): '{key}' must be"), text)
    for section, words in (({"arcs": ["NNE"]}, "distinct compass words"), ({"arcs": ["n"]}, "distinct compass words"),
                           ({"arcs": ["N", "N"]}, "distinct compass words"), ({"arcs": "N"}, "distinct compass words"),
                           ({"style": "city"}, "mountains or skyline"), ({"seed": 1.5}, "whole number"),
                           ({"palette": []}, "1–6 colours"), ({"palette": ["pink"]}, "1–6 colours"),
                           ({"palette": ["#ff00aa"] * 7}, "1–6 colours"), ({"palette": "#ff00aa"}, "1–6 colours"),
                           ({"width": 3}, "unknown key(s) width"), ("N", "must be an object")):
        text = refusal(section)
        check_true(f"{section!r} refused", text.startswith("section 1") and words in text, text)
    check("palette in capitals", refusal({"palette": ["#FF00AA"]}), "")
    for section, good in (({"height_m": 120, "tower_min_m": 110}, True), ({"height_m": 120, "tower_min_m": 111}, False),
                          ({"height_m": 40}, True), ({"height_m": 39}, False)):
        text = refusal({"style": "skyline", **section})
        check_true(f"skyline {section} {'passes' if good else 'refused'}",
                   text == "" if good else "at least 10 m below" in text, text)
        check(f"mountains {section} pass", refusal(section), "")
    check("a direction in two sections", refusal(NORTH, {"arcs": ["E", "NE"]}),
          "section 2 (E, NE): direction NE already belongs to section 1 (N, NE, NW)")
    text = refusal({}, SOUTH)
    check_true("all around beside another", text.startswith("section 1 (all around): ") and "only one" in text, text)
    check("all around alone", refusal({}), "")
    check("eight sections", refusal(*({"arcs": [w]} for w in backdrop.SEGMENTS)), "")
    check_true("nine sections", refusal(*({"arcs": [w]} for w in backdrop.SEGMENTS), {"arcs": ["N"]}))
    check_true("no list", "must be a list" in error_of(backdrop.validate_settings, {"backdrop_sections": "N"}))
    check_true("on without a section", "no section" in error_of(backdrop.validate_settings, {"backdrop_enabled": True}))
    check("off without a section", error_of(backdrop.validate_settings, {"backdrop_enabled": False}), "")
    fields = {k: v for k, v in SECTIONS["game"]["fields"].items() if k.startswith("backdrop")}
    check("the schema holds the switch and the list", sorted(fields), ["backdrop_enabled", "backdrop_sections"])
    check("...off and empty by default", (fields["backdrop_enabled"]["default"], fields["backdrop_sections"]["default"]),
          (False, []))

    print("\n[6] the payload")
    check("off", payload_of({"backdrop_enabled": False, "backdrop_sections": [NORTH]}), {})
    check("nothing stored", payload_of({}), {})
    check("on without a section", payload_of({"backdrop_enabled": True}), {})
    north_block = {"height_m": 200.0, "seed": 7, "arcs": [[112.5, 247.5]]}
    south_block = {"height_m": 150.0, "seed": 1, "arcs": [[292.5, 427.5]], "style": "skyline", "tower_min_m": 40.0,
                   "density": 0.6, "palette": ["#ff2bd6", "#00e5ff", "#ffb000", "#7cff4f"]}
    check("one section", payload_of(on(NORTH)), {"backdrop": north_block})
    check("two: a list in the order of the ring, no `backdrop`", payload_of(on(NORTH, SOUTH)),
          {"backdrops": [south_block, north_block]})
    three = payload_of(on(NORTH, {"arcs": ["E"], "style": "skyline", "air_traffic": 2}, SOUTH))["backdrops"]
    # S…SE and E touch at 67.5, E and NE at 112.5.
    check("three: S, E, N", [b["arcs"] for b in three], [[[292.5, 433.5]], [[61.5, 118.5]], [[106.5, 247.5]]])
    check("...air traffic with its section", [b.get("air_traffic") for b in three],
          [None, {"lanes": 2, "density": 0.4}, None])
    backdrop._warned.clear()
    with captured_warnings() as said:
        broken = [payload_of(on({"arcs": ["E"], "height_m": 5}, NORTH)) for _ in range(3)]
    check("an unusable one falls away, the other stands alone without a seam", broken, [{"backdrop": north_block}] * 3)
    check_true("...said once, by name", len(said) == 1 and "section 1 (E): 'height_m'" in said[0], f"{said}")
    with captured_warnings() as said:
        check("a doubled direction costs the later section", payload_of(on(NORTH, {"arcs": ["N", "S"]})),
              {"backdrop": north_block})
        check("all around beside another falls away", payload_of(on({}, NORTH)), {"backdrop": north_block})
        check("no list: nothing", payload_of({"backdrop_enabled": True, "backdrop_sections": "N"}), {})
        check("a switch that is no switch: off", payload_of({"backdrop_enabled": "yes", "backdrop_sections": [NORTH]}), {})
    check("four problems, four warnings", len(said), 4)
    with captured_warnings() as quiet:
        payload_of(on(NORTH, SOUTH))
    check("RED COUNTER-PROBE: clean sections say nothing", len(quiet), 0)

    db.init_schema()
    config._CONFIG["game"] = {}
    plain = list(build_worldmap_payload(show_all=True))
    check_true("the worldmap: no key without one", not {"backdrop", "backdrops"} & set(plain))
    for sections, key in (([NORTH], "backdrop"), ([NORTH, SOUTH], "backdrops")):
        config._CONFIG["game"] = on(*sections)
        worldmap = build_worldmap_payload(show_all=True)
        check(f"...{len(sections)} section(s): `{key}` after client_features, the rest as before",
              list(worldmap), [k for p in plain for k in ((p, key) if p == "client_features" else (p,))])
        check("...with the payload above", {key: worldmap[key]}, backdrop.get_payload())

    print(f"\n[7] the migration, against backdrop.py of {BASE_COMMIT}")
    old = module_of_the_base_commit()
    seen = 0
    for name, flat in FLAT_WORLDS.items():
        game = {f"backdrop_{k}": v for k, v in flat.items()}
        config._CONFIG["game"] = copy.deepcopy(game)
        block = old.get_backdrop()
        before = json.dumps({"backdrop": block} if block else {})
        seen += bool(block)
        new = copy.deepcopy(game)
        migrate(new)
        check(f"{name}: byte-equal", json.dumps(payload_of(new)), before)
        check(f"{name}: valid", error_of(backdrop.validate_settings, new), "")
        check_true(f"{name}: the flat settings are gone", not set(FLAT_KEYS) & set(new), f"{sorted(new)}")
        again = copy.deepcopy(new)
        check_true(f"{name}: the second run changes nothing", migrate(again) is False and again == new)
    check("...the table really draws (18 of 21 are on)", seen, 18)
    for name, game in (("nothing", {}), ("another setting", {"max_slope_deg": 35}), ("switched off", {"backdrop_enabled": False}),
                       ("a stored list", on(SOUTH))):
        same = copy.deepcopy(game)
        check(f"{name}: untouched", (migrate(same), same), (False, game))
    game = {"backdrop_enabled": False, "backdrop_style": "mountains", "backdrop_seed": 1, "backdrop_arc": ""}
    check("defaults spelled out are nothing set", (migrate(game), game), (True, {"backdrop_enabled": False}))
    game = {**on(SOUTH), "backdrop_seed": 5}
    check("a stored list is never overwritten", (migrate(game), game), (True, on(SOUTH)))
    game = {"backdrop_enabled": False, "backdrop_style": "skyline", "backdrop_arc": "S,SW", "backdrop_density": 0.3}
    migrate(game)
    check("switched off keeps the dials", game, {"backdrop_enabled": False, "backdrop_sections": [
        {"arcs": ["S", "SW"], "style": "skyline", "density": 0.3}]})

    world, instance = STORAGE / "w" / "config.json", STORAGE / "i" / "config.json"
    world.parent.mkdir()
    instance.parent.mkdir()
    instance.write_text("{}", encoding="utf-8")
    stored = {"game": {"backdrop_enabled": True, "backdrop_height_m": 60.0, "backdrop_seed": 7, "max_slope_deg": 35}}
    world.write_text(json.dumps(stored), encoding="utf-8")
    config.load(world, instance)
    check("load() migrates in memory", backdrop.get_payload(),
          {"backdrop": {"height_m": 60.0, "seed": 7, "arcs": [[0.0, 360.0]]}})
    check("...and leaves the file", json.loads(world.read_text(encoding="utf-8")), stored)
    check("migrate_file() writes", config.migrate_file(world, instance), True)
    check("...the section", json.loads(world.read_text(encoding="utf-8")), {"game": {
        "backdrop_enabled": True, "max_slope_deg": 35,
        "backdrop_sections": [{"arcs": [], "style": "mountains", "height_m": 60.0, "seed": 7}]}})
    kept = [json.loads(p.read_text(encoding="utf-8")) for p in (world.parent / ".config-history").rglob("config.json")]
    check("...with a backup of the old file", kept, [stored])
    check("...once", config.migrate_file(world, instance), False)

    print("\n[8] saving")

    def save(game):
        with config._LOCK:
            revision = config_admin.issue_revision(config_scope.WORLD)
        # An emptied list is asked for, not a stale page: past the drop guard, to the backdrop's own check.
        config_admin.save_layer(config_scope.WORLD, {"game": game}, base_revision=revision,
                                confirm_drop=[backdrop.SECTIONS_PATH])

    save(on(NORTH, SOUTH))
    check("Setup saves two sections", len(backdrop.get_payload().get("backdrops", [])), 2)
    for game in (on(NORTH, {"arcs": ["N"]}), on({"height_m": 10}), on(), {"backdrop_enabled": True, "backdrop_sections": ""}):
        text = error_of(save, game)
        check_true(f"Setup refuses {json.dumps(game)[:70]}", text.startswith("far backdrop: "), text)
        text = error_of(config_admin.set_world_values, {f"game.{k}": v for k, v in game.items()})
        check_true("...and so does set_world_values", text, text)
    check("...and nothing was written", len(backdrop.get_payload().get("backdrops", [])), 2)

    print(f"\n{CHECKED} checks, {len(FAILURES)} failed")
    for f in FAILURES:
        print(f"  ✗ {f}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
