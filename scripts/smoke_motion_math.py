#!/usr/bin/env python3
"""Smoke: the arithmetic of moving scenery (Paket 6 stages 2 to 5) — pure functions, no world.

Usage:
    ./.venv/bin/python scripts/smoke_motion_math.py            # check
    ./.venv/bin/python scripts/smoke_motion_math.py --write    # write the shared vectors again

By hand:
(a) 3 frames, 4 s each, cut: t 0 -> 0, 3.999 -> 0, 4 -> 1, 11.9 -> 2, 12 -> 0; the next one is always frame + 1.
(b) fade 1 s before the change: t 3 -> mix 0, 3.5 -> smoothstep(.5) = .5, 3.25 -> .25^2 * 2.5 = .15625, 4 -> frame 1, mix 0.
    Interval 1 s: the fade is half of it: t .5 -> 0, .75 -> .5.
(c) One frame, fade: mix 0 at any time (nothing to change to).
(d) scroll .5 m/s over 2 m: t 1 -> .25, 4 -> 0, 7 -> .75.
(e) Light: #ff0000 -> #0000ff at mix .5 = linear (.5, 0, .5).
(f) flicker: at t = .75 (a quarter of 3 s) 1.0, at 2.25 .65 — outside an outage; an outage is .08 and lasts .15 s.
(g) Accidents over 20 000 s: glitch "often" starts in 25 % of the seconds (+-1.5 points), "rare" in 5 %, "none" never;
    each stays inside its second. An outage 20 %, a collapse 8 %.
(h) hologram turn 8 s: t 2 -> 90 deg, 8 -> 0; bob .1 m, 4 s: t 1 -> +.1, 3 -> -.1, no turning; still: nothing moves.
(i) Long uptime: at t = 1e7 + 5 s the 4 s screen is at k = floor(2500001.25), frame 2500001 mod 3 = 2.
    (2500001 = 3 * 833333 + 2)
(j) spin 60 rpm: a quarter second = 90 deg, one second = a full turn; reversed the other way round; another seed stands elsewhere.
(k) sway +-10 deg: still air stays inside .2 * 10 = 2 deg; full wind along the swing stays inside 10 + 5 and leans 5 deg on
    average (the sines average out), against it -5, across it 0.
(l) blink 2 s, half on: t 0 on, .99 on, 1 off, 1.99 off, 2 on; phase .5 turns it round. double 3 s, share .6: on for u < .2 and
    .4 … .6, so t .5 on, .9 off, 1.5 on, 2 off. sequence 3 / 1 / 2 s: t 0 -> 0, 3 -> 1, 4 -> 2, 5.9 -> 2, 6 -> 0.
(m) steam 2.1 m high: at .7 m/s one puff lives 3 s, so a second is a third of the way; medium 10 puffs, alpha .16, in full rain
    .16 * 1.6 = .256.
(n) train of 4 cars of 18 m (72 m) at 12 m/s every 120 s, 10 s late, on 240 m: its way is 312 m = 26 s. t 9.9 none, 10 nose at
    0, 20 at 120 m, 30 at 240 m (the tail still on it), 35.9 at 310.8 m, 36 gone, 130 the next one at 0; t 0 none (the run
    before left at -110). Every 20 s: two trains at t 35 (runs 0 and 1, noses at 300 and 60 m).
(o) sparks in 30 % of the seconds. Lamps: 30 m off or more keep all their light, within 4 m between .3 and 1.
(p) Two drones on 100 m at 5 m/s, there and back = 200 m = 40 s; from the second t0 on which the first one starts: +4 s it is at
    20 m, the second one half a round ahead at 120 = 80 m on its way back (180 deg). At +19 s 95 m, still ahead (0 deg), at +20
    the end, half turned (90), at +21 95 m again (180), +30 50 m, +40 back at the start, half turned again (270), +41 5 m (0).
(q) "through": at 12.5 m half of it is there (25 m of fading), at 50 m all, at 95 m a fifth; a loop never fades.
(r) A searchlight stays within its sweep of 8 m and reaches at least 7.9 m on both axes over 1000 s; its x comes back after 12 s.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.motion_math import (blink_state, flight_at, hologram_state, search_aim, screen_state, spin_deg, steam_look, sway_deg, train_runs,  # noqa: E402
                                  train_shake, train_spark)
from app.core.window_glow import hash01  # noqa: E402

VECTORS = ROOT / "shared" / "test-vectors" / "motion.json"
failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def near(a, b, eps=1e-9):
    return abs(a - b) <= eps


def screen(**over):
    return {"kind": "screen", "frames": 3, "mode": "slideshow", "interval_s": 4, "transition": "cut", "speed_mps": 0.5,
            "run_m": 2, "glitch": "none", "colors": ["#ff0000", "#0000ff", "#00ff00"], "seed": 11, **over}


def holo(**over):
    return {"kind": "hologram", "mode": "turn", "period_s": 8, "amplitude_m": 0.1, "flicker": False, "seed": 5, **over}


CUT, FADE = screen(), screen(transition="fade")
for t, frame in ((0, 0), (3.999, 0), (4, 1), (11.9, 2), (12, 0), (1e7 + 5, 2)):
    s = screen_state(CUT, t)
    check(f"(a/i) t {t:g}: frame {frame}", (s["frame"], s["next"], s["mix"]) == (frame, (frame + 1) % 3, 0), s)
for t, mix in ((3, 0), (3.25, .15625), (3.5, .5), (4, 0)):
    check(f"(b) t {t:g}: mix {mix}", near(screen_state(FADE, t)["mix"], mix), screen_state(FADE, t))
SHORT = screen(transition="fade", interval_s=1)
check("(b) a 1 s interval fades over its second half",
      near(screen_state(SHORT, .5)["mix"], 0) and near(screen_state(SHORT, .75)["mix"], .5))
ONE = screen(frames=1, transition="fade", colors=["#ff0000"])
check("(c) one frame never blends", all(screen_state(ONE, t / 7)["mix"] == 0 for t in range(100)))
SCROLL = screen(mode="scroll")
for t, off in ((1, .25), (4, 0), (7, .75)):
    check(f"(d) t {t}: offset {off}", near(screen_state(SCROLL, t)["offset"], off))
check("(e) the light blends linearly",
      all(near(a, b) for a, b in zip(screen_state(FADE, 3.5)["color"], (.5, 0, .5))), screen_state(FADE, 3.5))

FLICK = screen(mode="flicker")
grid = [i / 100 for i in range(2_000_00)]
gains = [screen_state(FLICK, t)["gain"] for t in grid]
pulse = [0.825 + 0.175 * math.sin(2 * math.pi * t / 3) for t in grid]
check("(f) pulse or outage, nothing else", all(near(g, p) or near(g, .08) for g, p in zip(gains, pulse)))
check("(f) the pulse runs .65 … 1", near(pulse[75], 1) and near(pulse[225], .65))


def starts(state, active, seconds=20000, per=20):
    """Share of the seconds with an accident, sampled every 0.05 s."""
    return sum(any(active(state(s + i / per)) for i in range(per)) for s in range(seconds)) / seconds


for level, share in (("often", .25), ("rare", .05), ("none", 0)):
    got = starts(lambda t, m=screen(glitch=level): screen_state(m, t), lambda s: s["glitch"] > 0)
    check(f"(g) glitch {level}: {share:.0%} of the seconds", abs(got - share) <= .015 and (share or got == 0), got)
got = starts(lambda t: screen_state(FLICK, t), lambda s: near(s["gain"], .08))
check("(g) outage 20 %", abs(got - .2) <= .015, got)
COLLAPSE = holo(flicker=True)
got = starts(lambda t: hologram_state(COLLAPSE, t), lambda s: near(s["gain"], .15))
check("(g) collapse 8 %", abs(got - .08) <= .015, got)

check("(h) turn", near(hologram_state(holo(), 2)["yaw_deg"], 90) and near(hologram_state(holo(), 8)["yaw_deg"], 0))
BOB = holo(mode="bob", period_s=4)
check("(h) bob", near(hologram_state(BOB, 1)["lift_m"], .1) and near(hologram_state(BOB, 3)["lift_m"], -.1)
      and hologram_state(BOB, 1)["yaw_deg"] == 0)
check("(h) still", hologram_state(holo(mode="still"), 3) == {"yaw_deg": 0, "lift_m": 0, "gain": 1})

SPIN = {"kind": "spin", "axis": "y", "rpm": 60, "reverse": False, "seed": 7}
SPIN_BACK = {**SPIN, "reverse": True}
start = spin_deg(SPIN, 0)
check("(j) a quarter second is 90 deg", near((spin_deg(SPIN, .25) - start) % 360, 90, 1e-6), (start, spin_deg(SPIN, .25)))
check("(j) a second is a full turn", near(math.cos(math.radians(spin_deg(SPIN, 1) - start)), 1))
check("(j) reversed", near((spin_deg(SPIN_BACK, 0) - spin_deg(SPIN_BACK, .25)) % 360, 90, 1e-6))
check("(j) another seed stands elsewhere", abs(spin_deg({**SPIN, "seed": 8}, 0) - start) > 1)
SWAY = {"kind": "sway", "pivot": "top", "axis": "x", "amplitude_deg": 10, "period_s": 3, "seed": 21}
long = [i * .05 for i in range(3 * 17 * 20 * 4)]
calm = [sway_deg(SWAY, t, 0, 1) for t in long]
check("(k) still air: inside 2 deg, and moving", 1 < max(map(abs, calm)) <= 2 + 1e-9, max(map(abs, calm)))
for along, lean in ((1, 5), (-1, -5), (0, 0)):
    storm = [sway_deg(SWAY, t, 1, along) for t in long]
    check(f"(k) storm, along {along}: leans {lean} deg", abs(sum(storm) / len(storm) - lean) < .1
          and max(abs(a - lean) for a in storm) <= 10 + 1e-9, sum(storm) / len(storm))
BLINK = {"kind": "blink", "pattern": "blink", "period_s": 2, "on_share": .5, "phase": 0}
DOUBLE = {"kind": "blink", "pattern": "double", "period_s": 3, "on_share": .6, "phase": 0}
SEQUENCE = {"kind": "blink", "pattern": "sequence", "parts": ["r", "y", "g"], "seconds": [3, 1, 2]}
for m, t, on in ((BLINK, 0, True), (BLINK, .99, True), (BLINK, 1, False), (BLINK, 1.99, False), (BLINK, 2, True),
                 ({**BLINK, "phase": .5}, 0, False), (DOUBLE, .5, True), (DOUBLE, .9, False), (DOUBLE, 1.5, True), (DOUBLE, 2, False)):
    check(f"(l) {m['pattern']} t {t}: {'on' if on else 'off'}", blink_state(m, t) == {"on": on, "part": -1}, blink_state(m, t))
for t, lit in ((0, 0), (3, 1), (4, 2), (5.9, 2), (6, 0)):
    check(f"(l) sequence t {t}: part {lit}", blink_state(SEQUENCE, t) == {"on": True, "part": lit}, blink_state(SEQUENCE, t))
STEAM = {"kind": "steam", "size_m": .5, "height_m": 2.1, "amount": "medium", "color": "#cfd6da", "seed": 3}
now, later = steam_look(STEAM, 10, 0), steam_look(STEAM, 11, 1)
check("(m) a third of the way in a second", near((later["age"] - now["age"]) % 1, 1 / 3), (now, later))
check("(m) 10 puffs, .16 dry, .256 in the rain", now["puffs"] == 10 and near(now["alpha"], .16) and near(later["alpha"], .256))

TRAIN = {"interval_s": 120, "offset_s": 10, "speed_mps": 12, "cars": 4, "car_m": 18, "seed": 21}
BUSY = {**TRAIN, "interval_s": 20}
for m, t, want in ((TRAIN, 9.9, []), (TRAIN, 10, [(0, 0)]), (TRAIN, 20, [(0, 120)]), (TRAIN, 30, [(0, 240)]), (TRAIN, 35.9, [(0, 310.8)]),
                   (TRAIN, 36, []), (TRAIN, 130, [(1, 0)]), (TRAIN, 0, []), (BUSY, 35, [(0, 300), (1, 60)])):
    got = [(r["run"], round(r["head_m"], 6)) for r in train_runs(m, 240, t)]
    check(f"(n) every {m['interval_s']} s, t {t}: {want}", got == want, got)
lit = sum(any(train_spark(TRAIN, s + i / 20) for i in range(20)) for s in range(5000)) / 5000
check("(o) sparks in 30 % of the seconds", abs(lit - .3) < .02, lit)
close = [train_shake(TRAIN, i / 7, 3) for i in range(2000)]
check("(o) lamps", all(train_shake(TRAIN, i / 7, 30) == 1 for i in range(50)) and min(close) >= .3 and max(close) <= 1 and min(close) < .35 and max(close) > .95)

FLY = {"route": "back_and_forth", "count": 2, "speed_mps": 5, "seed": 77, "searchlight": {"sweep_m": 8, "period_s": 12}}
begin = (1 - hash01(77, 0)) * 40
for after, i, s, turn in ((4, 0, 20, 0), (4, 1, 80, 180), (19, 0, 95, 0), (20, 0, 100, 90), (21, 0, 95, 180), (30, 0, 50, 180), (40, 0, 0, 270), (41, 0, 5, 0)):
    got = flight_at(FLY, 100, begin + after, i)
    check(f"(p) {after} s, drone {i}: {s} m, {turn} deg", near(got["s"], s, 1e-6) and near(got["turn_deg"], turn, 1e-4) and got["keep"] == 1, got)
THROUGH, LOOP = {**FLY, "route": "through", "count": 1}, {**FLY, "route": "loop", "count": 3}
begin = (1 - hash01(77, 0)) * 20
for s, keep in ((12.5, .5), (50, 1), (95, .2)):
    got = flight_at(THROUGH, 100, begin + s / 5, 0)
    check(f"(q) through at {s} m: {keep}", near(got["s"], s, 1e-6) and near(got["keep"], keep, 1e-6) and got["turn_deg"] == 0, got)
    check("(q) a loop is all there", flight_at(LOOP, 100, begin + s / 5, 0)["keep"] == 1)
aims = [search_aim(FLY, i / 10, 1) for i in range(10000)]
check("(r) the sweep", all(max(abs(v) for v in a) <= 8 for a in aims) and all(max(a[k] for a in aims) > 7.9 and min(a[k] for a in aims) < -7.9 for k in (0, 1))
      and near(search_aim(FLY, 3, 0)[0], search_aim(FLY, 15, 0)[0], 1e-9))

times = [0, .75, 1.3, 2.25, 3.25, 3.5, 4, 11.9, 57.37, 1234.56, 86400.2, 1e7 + 5] + [i * .37 for i in range(1, 60)]
fixtures = {"CUT": CUT, "FADE": FADE, "SHORT": SHORT, "ONE": ONE, "SCROLL": SCROLL, "FLICKER": FLICK,
            "TICKER_GLITCH": screen(mode="ticker", glitch="often"), "RARE": screen(glitch="rare", seed=99),
            "TURN": holo(), "BOB": BOB, "STILL": holo(mode="still"), "COLLAPSE": COLLAPSE}
cases = []
for i, (name, m) in enumerate(fixtures.items(), 1):
    fn, state = ("screen", screen_state) if m["kind"] == "screen" else ("hologram", hologram_state)
    cases += [{"label": f"[{i}] {name} t {t!r}", "fn": fn, "args": [{"$fixture": name}, t], "expect": state(m, t)} for t in times]
small = {"SPIN": SPIN, "SPIN_BACK": SPIN_BACK, "SWAY": SWAY, "BLINK": BLINK, "DOUBLE": DOUBLE, "SEQUENCE": SEQUENCE, "STEAM": STEAM}
for name, m in small.items():
    # Neither a boundary of a pattern nor a wrap of an angle: there the last bit decides, not the rule.
    for t in [.3, .8, 1.3, 2.25, 3.3, 4.7, 57.37, 1234.56, 86400.2, 1e6 + 5.3]:
        fn, args = {"spin": (spin_deg, [t]), "blink": (blink_state, [t]), "steam": (steam_look, [t, .4]),
                    "sway": (sway_deg, [t, .6, -.5])}[m["kind"]]
        cases.append({"label": f"{name} t {t!r}", "fn": m["kind"], "args": [{"$fixture": name}, *args], "expect": fn(m, *args)})
for name, m in {"TRAIN": TRAIN, "BUSY": BUSY}.items():
    for t in [3.3, 12.7, 35.3, 57.37, 1234.56, 86400.2, 1e6 + 5.3]:
        cases.append({"label": f"{name} t {t!r}", "fn": "train", "args": [{"$fixture": name}, 240, t, 12.5],
                      "expect": {"runs": train_runs(m, 240, t), "spark": train_spark(m, t), "shake": train_shake(m, t, 12.5)}})
for name, m in {"FLY": FLY, "THROUGH": THROUGH, "LOOP": LOOP}.items():
    for t in [3.3, 12.7, 35.3, 57.37, 1234.56, 86400.2, 1e6 + 5.3]:
        cases.append({"label": f"{name} t {t!r}", "fn": "flight", "args": [{"$fixture": name}, 137.5, t],
                      "expect": [{**flight_at(m, 137.5, t, i), "aim": list(search_aim(m, t, i))} for i in range(m["count"])]})
fixtures.update({"FLY": FLY, "THROUGH": THROUGH, "LOOP": LOOP})
fixtures.update(small)
fixtures.update({"TRAIN": TRAIN, "BUSY": BUSY})
doc = {"format": "anima-test-vectors/1", "source": "scripts/smoke_motion_math.py",
       "comment": "Paket 6. Written by the smoke (--write) after its hand numbers passed; the drift guard between motion_math.py and MotionMath.cs.",
       "fixtures": fixtures, "cases": cases}
if "--write" in sys.argv and not failures:
    VECTORS.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
stored = json.loads(VECTORS.read_text(encoding="utf-8")) if VECTORS.exists() else {}
check("shared/test-vectors/motion.json holds these numbers", stored == json.loads(json.dumps(doc)))

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all ok'}")
sys.exit(1 if failures else 0)
