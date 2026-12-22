"""Moving scenery as pure functions of the motion clock (Paket 6 D7).

The client computes the same numbers (native/Core/Scene/MotionMath.cs, vectors
shared/test-vectors/motion.json); the server uses them for tests only. ``t`` =
``timeutils.motion_time()`` in seconds, so every client shows the same picture
and a frozen world stands still. Every accident (glitch, outage, collapse) is a
hash of the prop's seed and a time slot, never a random number.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Tuple

from app.core.window_glow import hash01

#: A fade takes this long, but at most half the interval.
FADE_S = 1.0
#: Chance per second that a glitch starts, and how long it lasts.
GLITCH_SHARE = {"none": 0.0, "rare": 0.05, "often": 0.25}
GLITCH_S = 0.25
#: Glitch patterns per second (the picture tears anew this often).
GLITCH_HZ = 20
#: The flicker mode: an outage in this share of the seconds, its length and rest.
OUTAGE_SHARE, OUTAGE_S, OUTAGE_GAIN = 0.2, 0.15, 0.08
PULSE_PERIOD_S = 3.0
#: A hologram's collapse.
COLLAPSE_SHARE, COLLAPSE_S, COLLAPSE_GAIN = 0.08, 0.2, 0.15
#: The offsets that keep the accidents of one seed independent of each other.
_GLITCH, _OUTAGE, _COLLAPSE = 1, 2, 3


def _smooth(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def _burst(seed: int, t: float, share: float, length: float) -> bool:
    """Is an accident running? At most one per second, wholly inside it."""
    k = math.floor(t)
    if hash01(seed, 2 * k) >= share:
        return False
    start = (1 - length) * hash01(seed, 2 * k + 1)
    return start <= t - k < start + length


def _linear(colour: str) -> List[float]:
    out = []
    for i in (1, 3, 5):
        c = int(colour[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4)
    return out


def screen_state(m: Dict[str, Any], t: float) -> Dict[str, Any]:
    """``{frame, next, mix, offset, gain, glitch, color}`` of a screen: the two
    pictures and how far the second covers the first, the run of a scrolling
    picture as a share of its length, the brightness, the glitch pattern (0 =
    none) and the LINEAR colour of its light."""
    n, interval = int(m["frames"]), float(m["interval_s"])
    k = math.floor(t / interval)
    frame, following = k % n, (k + 1) % n
    mix = 0.0
    if n > 1 and m.get("transition") == "fade":
        fade = min(FADE_S, interval / 2)
        mix = _smooth((t - k * interval - (interval - fade)) / fade)
    offset = 0.0
    if m["mode"] in ("scroll", "ticker"):
        run = t * float(m["speed_mps"]) / float(m["run_m"])
        offset = run - math.floor(run)
    seed, gain = int(m["seed"]), 1.0
    if m["mode"] == "flicker":
        gain = 0.825 + 0.175 * math.sin(2 * math.pi * t / PULSE_PERIOD_S)
        if _burst(seed + _OUTAGE, t, OUTAGE_SHARE, OUTAGE_S):
            gain = OUTAGE_GAIN
    glitch = 0
    if _burst(seed + _GLITCH, t, GLITCH_SHARE[m.get("glitch") or "none"], GLITCH_S):
        glitch = 1 + math.floor(t * GLITCH_HZ) % 4096
    a, b = _linear(m["colors"][frame]), _linear(m["colors"][following])
    return {"frame": frame, "next": following, "mix": mix, "offset": offset, "gain": gain,
            "glitch": glitch, "color": [x + (y - x) * mix for x, y in zip(a, b)]}


def hologram_state(m: Dict[str, Any], t: float) -> Dict[str, float]:
    """``{yaw_deg, lift_m, gain}`` of a hologram."""
    turn = t / float(m["period_s"])
    turn -= math.floor(turn)
    gain = 1.0
    if m.get("flicker") and _burst(int(m["seed"]) + _COLLAPSE, t, COLLAPSE_SHARE, COLLAPSE_S):
        gain = COLLAPSE_GAIN
    return {"yaw_deg": 360 * turn if m["mode"] == "turn" else 0.0,
            "lift_m": float(m.get("amplitude_m") or 0) * math.sin(2 * math.pi * turn) if m["mode"] == "bob" else 0.0,
            "gain": gain}


# ── Small motions (stage 3) ─────────────────────────────────────────────

#: Share of the sway left in still air, and the lean in full wind (× amplitude).
SWAY_CALM, SWAY_LEAN = 0.2, 0.5
#: The second, slower swing: its share and its period (× the first).
SWAY_SECOND, SWAY_SECOND_PERIOD = 0.3, 1.7
#: Steam: how fast it climbs, puffs and densest alpha per amount, what full rain adds.
STEAM_RISE_MPS, STEAM_RAIN = 0.7, 0.6
STEAM_PUFFS = {"light": 6, "medium": 10, "heavy": 16}
STEAM_ALPHA = {"light": 0.10, "medium": 0.16, "heavy": 0.24}


def spin_deg(m: Dict[str, Any], t: float) -> float:
    """The angle of a fan, 0…360; neighbours stand apart by their seed."""
    turn = t * float(m["rpm"]) / 60
    turn = (turn - math.floor(turn) + hash01(int(m["seed"]), 0)) % 1.0
    return 360 * (1 - turn if m.get("reverse") else turn)


def sway_deg(m: Dict[str, Any], t: float, wind: float, along: float) -> float:
    """The swing at wind strength 0…1; ``along`` −1…1 = how much of the wind
    blows toward the side the free end moves to at a positive angle."""
    seed, period = int(m["seed"]), float(m["period_s"])
    a, b = t / period, t / (period * SWAY_SECOND_PERIOD)
    osc = ((1 - SWAY_SECOND) * math.sin(2 * math.pi * (a - math.floor(a) + hash01(seed, 0)))
           + SWAY_SECOND * math.sin(2 * math.pi * (b - math.floor(b) + hash01(seed, 1))))
    return float(m["amplitude_deg"]) * ((SWAY_CALM + (1 - SWAY_CALM) * wind) * osc + SWAY_LEAN * wind * along)


def blink_state(m: Dict[str, Any], t: float) -> Dict[str, Any]:
    """``{on, part}``: whether the lamp burns; of a sequence the burning part."""
    if m["pattern"] == "sequence":
        seconds = [float(s) for s in m["seconds"]]
        at = t - math.floor(t / sum(seconds)) * sum(seconds)
        for i, s in enumerate(seconds):
            if at < s:
                return {"on": True, "part": i}
            at -= s
        return {"on": True, "part": len(seconds) - 1}
    u = t / float(m["period_s"]) + float(m.get("phase") or 0)
    u -= math.floor(u)
    share = float(m["on_share"])
    on = u < share if m["pattern"] == "blink" else u < share / 3 or 2 * share / 3 <= u < share
    return {"on": on, "part": -1}


def steam_look(m: Dict[str, Any], t: float, rain: float) -> Dict[str, float]:
    """``{puffs, age, alpha}``: puff i has lived the share frac(age + i / puffs)
    of its way up; alpha is the densest one."""
    life = float(m["height_m"]) / STEAM_RISE_MPS
    age = t / life + hash01(int(m["seed"]), 0)
    return {"puffs": STEAM_PUFFS[m["amount"]], "age": age - math.floor(age),
            "alpha": STEAM_ALPHA[m["amount"]] * (1 + STEAM_RAIN * rain)}


# ── Trains (stage 4) ────────────────────────────────────────────────────

#: The pantograph sparks in this share of the seconds, for so long.
SPARK_SHARE, SPARK_S = 0.3, 0.12
#: Lamps under the deck: steps per second, the deepest dip, and how far from the train it is full / gone.
SHAKE_HZ, SHAKE_DEPTH, SHAKE_FULL_M, SHAKE_END_M = 12, 0.7, 4.0, 30.0
_SPARK, _SHAKE = 4, 5


def train_runs(m: Dict[str, Any], length_m: float, t: float) -> List[Dict[str, Any]]:
    """The trains on a line of ``length_m`` now: ``[{run, head_m}]``, oldest first. Run k leaves the start of its way at
    ``offset_s + k * interval_s``; ``head_m`` is how far its nose has come (more than ``length_m`` while the tail is still on)."""
    speed, interval = float(m["speed_mps"]), float(m["interval_s"])
    at, way = t - float(m["offset_s"]), length_m + int(m["cars"]) * float(m["car_m"])
    out = []
    for k in range(math.ceil((at - way / speed) / interval), math.floor(at / interval) + 1):
        head = (at - k * interval) * speed
        if 0 <= head < way:
            out.append({"run": k, "head_m": head})
    return out


def train_spark(m: Dict[str, Any], t: float) -> bool:
    return _burst(int(m["seed"]) + _SPARK, t, SPARK_SHARE, SPARK_S)


def train_shake(m: Dict[str, Any], t: float, distance_m: float) -> float:
    """What a lamp ``distance_m`` from the passing train keeps of its light, 1 = all."""
    near = 1 - _smooth((distance_m - SHAKE_FULL_M) / (SHAKE_END_M - SHAKE_FULL_M))
    return 1 - SHAKE_DEPTH * near * hash01(int(m["seed"]) + _SHAKE, math.floor(t * SHAKE_HZ))


# ── Flight paths (stage 5) ──────────────────────────────────────────────

#: A drone turns round for so long at the end of its way; vehicles of a "through" way fade in and out over so many metres.
TURN_S = 2.0
FADE_M = 25.0
#: The second sweep of a searchlight runs this much slower than the first.
SWEEP_RATIO = 1.618


def flight_at(m: Dict[str, Any], length_m: float, t: float, i: int) -> Dict[str, float]:
    """Vehicle ``i`` now: ``{s, turn_deg, keep}`` — its arc length on the way, how far it is turned from the way's direction
    (0 = along it, 180 = against it) and how much of it is there (1 = all)."""
    speed, back = float(m["speed_mps"]), m["route"] == "back_and_forth"
    cycle = 2 * length_m if back else length_m
    u = t * speed / cycle + i / int(m["count"]) + hash01(int(m["seed"]), 0)
    s = (u - math.floor(u)) * cycle
    if not back:
        keep = 1.0 if m["route"] == "loop" else max(0.0, min(1.0, s / FADE_M, (length_m - s) / FADE_M))
        return {"s": s, "turn_deg": 0.0, "keep": keep}
    half = min(TURN_S / 2, length_m / speed / 2)
    if abs(s - length_m) < half * speed:
        turn = 180 * _smooth(.5 + (s - length_m) / speed / half / 2)
    else:
        near = s if s < length_m else s - cycle
        turn = 180 + 180 * _smooth(.5 + near / speed / half / 2) if abs(near) < half * speed else 0.0 if s < length_m else 180.0
    return {"s": s if s < length_m else cycle - s, "turn_deg": turn % 360, "keep": 1.0}


def search_aim(m: Dict[str, Any], t: float, i: int) -> Tuple[float, float]:
    """Where the searchlight of vehicle ``i`` points on the ground, in metres (x, z) from the point below it."""
    light, seed = m["searchlight"], int(m["seed"])
    a = t / float(light["period_s"]) + hash01(seed, 2 * i + 1)
    b = t / float(light["period_s"]) / SWEEP_RATIO + hash01(seed, 2 * i + 2)
    return (float(light["sweep_m"]) * math.sin(2 * math.pi * a), float(light["sweep_m"]) * math.sin(2 * math.pi * b))
