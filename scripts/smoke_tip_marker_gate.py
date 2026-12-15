#!/usr/bin/env python3
"""Smoke: a colour marker off the chest outline is rejected; a tip offset is an exact front-view move.

Usage:
    ./.venv/bin/python scripts/smoke_tip_marker_gate.py

Pure Python (``app/blender/scripts/tip_geometry.py`` has no bpy), no Blender, no world, no server.

Outline fixture (side coordinates, metres), shaped like the live case of 2026-12-10 and with the KEYS
``outline_locate`` returns (``circle`` [d, z, radius] — the radius lives there, never under ``radius``): centre
(d .09, z 1.232), circle radius .069, bottom 1.171, top 1.301.
[0] Every key ``marker_fits_outline`` reads from the outline is one ``outline_locate``'s return dict carries (read
    from the source of ``extension_bones.py``; 2026-12-13 the function read ``radius``, a key the outline never had,
    and a character's chest tips failed with KeyError 'radius'). Limits: 0.6 x .069 = .0414 from the centre; the lower quarter ends at
1.171 + .25 x .130 = 1.2035.

[1] The live marker pair at z 1.154 / 1.159, d .11: distance hypot(.02, .078) = .0805 > .0414 -> rejected,
    note "colour marker 81 mm from the outline centre > 41 mm".
[2] Both markers at the centre -> kept, note ''.
[3] Both 0.5 x radius (.0345) straight above the centre (z 1.2665 >= 1.2035) -> kept.
[4] Both .0345 straight below the centre (z 1.1975): inside the distance limit (34.5 < 41.4 mm) but below the
    lower quarter (1.2035 - 1.1975 = 6 mm) -> rejected, note "colour marker 6 mm below the outline's lower quarter".
[5] front_offset on the plane y = 0 (ray toward +Y hits y = 0 at the ray's x/z): start (.01, 0, 1.2), up .01,
    out .005 -> side +1 (.015, 0, 1.21), side -1 (.005, 0, 1.21), exactly.
[6] front_offset on a sphere of radius .1 around the origin, start at its front point (0, -.1, 0), up .05, out 0:
    the ray at x 0, z .05 hits y = -sqrt(.01 - .0025) = -.0866025 -> (0, -.0866025, .05): the height rises by
    exactly .05 (1e-9). The old surface walk went an ARC of .05: angle .5 rad, height .1 sin(.5) = .0479426,
    2.06 mm short.
[7] A ray that misses takes the nearest surface point of the moved point: start (0, -.1, 0), up .02 -> nearest
    called with (0, -.1, .02).
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "blender" / "scripts"))
import tip_geometry as tg  # noqa: E402

FAILS = []


def check(label, ok, info=""):
    print(("OK   " if ok else "FAIL ") + label + (f" — {info}" if info != "" else ""))
    if not ok:
        FAILS.append(label)


OUTLINE = {"centre": [.09, 1.232], "circle": [.09, 1.232, .069], "bottom": 1.171, "top": 1.301}

print("[0] the outline's keys")
import re  # noqa: E402
_src = (Path(__file__).resolve().parents[1] / "app" / "blender" / "scripts" / "extension_bones.py").read_text()
_body = _src[_src.index("def outline_locate("):]
_body = _body[:_body.index("\ndef ", 10)]
_ret = _body[_body.rindex("return ({"):]
_keys = set(re.findall(r"'(\w+)':", _ret[:_ret.index("},")]))
_read = set(re.findall(r"outline\['(\w+)'\]", Path(tg.__file__).read_text()))
check("marker_fits_outline reads only keys outline_locate returns", _read <= _keys and bool(_read),
      f"read {sorted(_read)}, returned {sorted(_keys)}")

print("[1] live case")
ok, note = tg.marker_fits_outline([(.11, 1.154), (.11, 1.159)], OUTLINE)
check("rejected", ok is False and note == "colour marker 81 mm from the outline centre > 41 mm", note)
print("[2] centre")
check("kept", tg.marker_fits_outline([(.09, 1.232)] * 2, OUTLINE) == (True, ""))
print("[3] half radius above")
check("kept", tg.marker_fits_outline([(.09, 1.232 + .0345)] * 2, OUTLINE) == (True, ""))
print("[4] half radius below")
ok, note = tg.marker_fits_outline([(.09, 1.232 - .0345)] * 2, OUTLINE)
check("rejected by the lower quarter", ok is False and note == "colour marker 6 mm below the outline's lower quarter",
      note)


def plane_ray(origin, direction):
    return (origin[0], 0.0, origin[2])


def ident_nearest(point):
    return tuple(point), (0.0, -1.0, 0.0)


print("[5] plane")
for side, want in ((1, (.015, 0.0, 1.21)), (-1, (.005, 0.0, 1.21))):
    got = tg.front_offset(plane_ray, ident_nearest, (.01, 0.0, 1.2), side, .01, .005)[0]
    check(f"side {side} -> {want}", max(abs(a - b) for a, b in zip(got, want)) < 1e-12, got)


def sphere_ray(origin, direction):
    x, z = origin[0], origin[2]
    rest = .01 - x * x - z * z
    return None if rest < 0 else (x, -math.sqrt(rest), z)


print("[6] sphere")
p = tg.front_offset(sphere_ray, ident_nearest, (0.0, -.1, 0.0), 1, .05, 0.0)[0]
check("height rises by exactly .05", abs(p[2] - .05) < 1e-9 and abs(p[1] + math.sqrt(.0075)) < 1e-9, p)
check("the old walk fell 2.06 mm short", abs(.1 * math.sin(.5) - .0479426) < 1e-7)

print("[7] ray miss")
seen = []
tg.front_offset(lambda o, d: None, lambda q: (seen.append(tuple(q)) or tuple(q), None), (0.0, -.1, 0.0), 1, .02, 0.0)
check("nearest of the moved point", seen == [(0.0, -.1, .02)], seen)

print("ALL OK" if not FAILS else f"{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
