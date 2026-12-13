#!/usr/bin/env python3
"""The game clock stands still while the server is stopped.

Usage:
    ./.venv/bin/python scripts/smoke_game_clock_downtime.py

No server, no world DB: app.models.world is stubbed with an in-memory world_kv
and timeutils.utc_now with a hand-driven system clock (same set-up as
smoke_world_freeze_clock.py), so everything is arithmetic on app/core/timeutils.py.

Why: the clock is anchor_game + (now - anchor_real) x factor, so a stopped server
counted as running time. A world whose server was down for 8.6 real days came
back 8.6 game days later and every game-time TTL fired at boot. Now the server
stamps a liveness instant (stamp_game_alive) and the boot removes the span since
(resume_game_clock).

Expected values, derived by hand (factor 2.0, game anchor Y0002-D100T12:00:00,
real anchor T0):

  A  running, T0+600 s            -> 12:00:00 + 600 x 2 s = 12:20:00
     stamp at +600; server down until +87000 (86400 s later)
     resume returns 87000 - 600 = 86400.0; clock right after = 12:20:00
     (without the resume: 12:20:00 + 86400 x 2 s = D102 12:20:00)
  B  +87300 (300 s after boot)    -> 12:20:00 + 300 x 2 s = 12:30:00
  C  resume again at +87300 with the last stamp still the one of +600 replaced
     by the boot stamp at +87000: removes 87300 - 87000 = 300.0, clock = the
     value at the stamp = 12:20:00. That is the contract ("since the last
     stamp") and the reason the lifespan calls it exactly once.
  D  frozen: freeze at +600 (12:20:00 stands), stamp, +87000: resume returns
     0.0, anchors untouched, clock 12:20:00; unfreeze at +87000, +87300
     -> 12:20:00 + 300 x 2 s = 12:30:00
  E  no stamp at all: 0.0, anchors untouched (clock at +87000 =
     12:00:00 + 87000 x 2 s = 174000 s = 2 d 0 h 20 min -> D102 12:20:00)
  F  fresh world without stored anchors: 0.0 and no game_time.anchor_* key
  G  stamp at +100, time jump to Y0003-D001T08:00:00 at +200, boot at +1000:
     the span since the stamp is 900 s, since the anchor 800 s -> removes
     800.0, clock right after = Y0003-D001T08:00:00
  H  the motion clock is untouched: motion_time() after the resume equals the
     value before it (same instant)
"""
import importlib
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

importlib.import_module("app")

_store = {}
_frozen = [False]

_fake_world = types.ModuleType("app.models.world")
_fake_world.get_world_setting = lambda k, d="", **_kw: _store.get(k, d)
_fake_world.set_world_setting = lambda k, v: _store.__setitem__(k, v)
_fake_world.is_world_frozen = lambda **_kw: _frozen[0]
sys.modules["app.models.world"] = _fake_world

from app.core import timeutils as T  # noqa: E402
from app.core.game_time import GameTime  # noqa: E402

_BASE = datetime(2030, 1, 1, tzinfo=timezone.utc)
_offset = [0.0]
T.utc_now = lambda: _BASE + timedelta(seconds=_offset[0])

FACTOR = 2.0
ANCHOR = GameTime.from_parts(2, 100, 12, 0, 0)
FAILURES = []


def check(label, got, expected):
    if got != expected:
        FAILURES.append(label)
        print(f"  FAIL {label}: {got!r} != {expected!r}")
    else:
        print(f"  ok   {label}: {got}")


def at(seconds):
    _offset[0] = float(seconds)


def now_game():
    return T.game_time().canonical()


def set_frozen(flag):
    _frozen[0] = flag
    T.invalidate_game_clock_cache()
    T.on_freeze_change(flag)


def reset_world(anchors=True):
    _store.clear()
    _frozen[0] = False
    at(0)
    if anchors:
        _store["game_time.anchor_real"] = T.utc_now().isoformat()
        _store["game_time.anchor_game"] = ANCHOR.canonical()
        _store["game_time.factor"] = repr(FACTOR)
        _store["game_time.anchors_frozen"] = "0"
    T.invalidate_game_clock_cache()


def anchors():
    return {k: v for k, v in _store.items() if k.startswith("game_time.anchor")}


print("A) a stop does not count")
reset_world()
at(600)
check("running, +600 s x2", now_game(), "Y0002-D100T12:20:00")
T.stamp_game_alive()
at(87000)
T.invalidate_game_clock_cache()          # a new process
check("unpatched clock would be two days on", now_game(), "Y0002-D102T12:20:00")
check("resume removes the downtime", T.resume_game_clock(), 86400.0)
check("clock resumes at the stamp", now_game(), "Y0002-D100T12:20:00")
T.stamp_game_alive()

print("B) and runs on")
at(87300)
check("+300 s x2 after boot", now_game(), "Y0002-D100T12:30:00")

print("C) a second call removes the uptime since the stamp")
check("second resume", T.resume_game_clock(), 300.0)
check("clock back at the stamp", now_game(), "Y0002-D100T12:20:00")

print("D) frozen world")
reset_world()
at(600)
set_frozen(True)
T.stamp_game_alive()
before = anchors()
at(87000)
T.invalidate_game_clock_cache()
check("frozen: nothing removed", T.resume_game_clock(), 0.0)
check("frozen: anchors untouched", anchors(), before)
check("frozen: clock stands", now_game(), "Y0002-D100T12:20:00")
set_frozen(False)
at(87300)
check("thawed: +300 s x2", now_game(), "Y0002-D100T12:30:00")

print("E) no stamp")
reset_world()
before = anchors()
at(87000)
T.invalidate_game_clock_cache()
check("no stamp: nothing removed", T.resume_game_clock(), 0.0)
check("no stamp: anchors untouched", anchors(), before)
check("no stamp: clock as before", now_game(), "Y0002-D102T12:20:00")

print("F) fresh world")
reset_world(anchors=False)
T.stamp_game_alive()
at(87000)
T.invalidate_game_clock_cache()
check("fresh: nothing removed", T.resume_game_clock(), 0.0)
check("fresh: no anchor written", anchors(), {})

print("G) stamp older than the anchor")
reset_world()
at(100)
T.stamp_game_alive()
at(200)
JUMP = GameTime.from_parts(3, 1, 8, 0, 0)
T.set_game_time(JUMP)
at(1000)
T.invalidate_game_clock_cache()
check("only the span since the anchor", T.resume_game_clock(), 800.0)
check("clock at the jump target", now_game(), "Y0003-D001T08:00:00")

print("H) motion clock untouched")
reset_world()
at(600)
T.stamp_game_alive()
at(87000)
T.invalidate_game_clock_cache()
m0 = T.motion_time()
T.resume_game_clock()
check("motion_time unchanged by the resume", T.motion_time(), m0)

if FAILURES:
    print(f"\nFAILED: {len(FAILURES)} check(s): {FAILURES}")
    sys.exit(1)
print("\nOK: game clock downtime")
