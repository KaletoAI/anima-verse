#!/usr/bin/env python3
"""Smoke: neon sign geometry and store (Paket 5, stage 1) — no Blender, no LLM.

Usage:
    ./.venv/bin/python scripts/smoke_sign_mesh.py

WHERE THE EXPECTED VALUES COME FROM
-----------------------------------
(a) Font: A–Z (26), ÄÖÜß (4), 0–9 (10) all have strokes; every stroke point
    lies in its cell (0…advance, 0…1; 0.021 tolerance for the short dashes that
    make a dot). At least 20 catalogue glyphs (requirement).
(b) "HOTEL" broken [3]: H0 O1 T2 E3 L4 -> exactly index 3, "E", is neon_off.
    "HOT\\nEL" broken [3] is the same E: line breaks do not count. A mode
    flicker entry gives neon_flicker_0.
(c) Size: band [3, 0.9] -> 3 x 0.9 x 0.12 m, floor 0, centred; BOTH tiers have
    exactly that box (the client scales by it). blade [0.7, 2.4] stands along
    z: width 0.16, depth 0.7. Every form keeps all vertices inside its box.
(d) The far tier has fewer triangles and still a tube primitive for every
    colour of the near one; the same spec gives the same bytes.
(e) Light: points one sign depth in front of the face (w = 2, u and v inside
    the box; a blade: u .5, w 1.25), no halo, colour = the first colour of a
    one-colour sign, lamps 2 at 3 m width (>= 3), none when all is broken.
    intensity of [3, 0.9] = 2 + 1.5*sqrt(2.7) = 4.46 -> 4.5; range 3 + 2*3 = 9.
(f) Refusals name the value: 25 characters, "漢", glyph "cat", colour "pink",
    size 13, broken 9 of 5 characters, broken on a box, roof on a wall, 24
    characters on 0.4 x 0.2 m.
(g) Store: create() gives a prop whose two tiers are selected, whose size is
    the built size and not estimated, generator "sign"; a second colour set is
    variant 1; no request for a reduced mesh remains (LOW exists). A rebuild
    renews the automatic description, never one somebody wrote.
(h) The blade reads left to right on both sides: for "AB" set in one row the
    centre of A lies at larger z than B on +x (viewer looks to -x, right = -z)
    and at smaller z on -x.
(j) Every triangle of tubes, plate and panel winds outwards (its normal agrees
    with the vertex normals): a renderer culls back faces, printed letters
    wound inwards vanish behind the panel (found in the first native picture).
    The pole triangles of a tube's round end have no area and count as fine.
(i) Admin routes: GET of a plain variant = the defaults, built false; PUT of
    "BAR" 1.5 x 0.5 builds it (size 1.5 x 0.5 in the variant, GET built true);
    a light set by hand (intensity 1.25) survives the next PUT; "size_m" 13 is
    a 400 naming size_m and leaves the sign as it was; variant 9 is a 404.
"""
import json
import os
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.core import paths  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="smoke_sign_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(TMP / "clips")
paths.init(TMP)
from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()
from app.core import props, sign_font, sign_mesh, sign_props  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def read(blob):
    """{material: positions} of a GLB."""
    size = struct.unpack("<I", blob[12:16])[0]
    doc, data = json.loads(blob[20:20 + size]), blob[28 + size:]
    out = {}
    for prim in doc["meshes"][0]["primitives"]:
        acc = doc["accessors"][prim["attributes"]["POSITION"]]
        view = doc["bufferViews"][acc["bufferView"]]
        out[doc["materials"][prim["material"]]["name"]] = np.frombuffer(
            data, "<f4", acc["count"] * 3, view["byteOffset"]).reshape(-1, 3)
    return out


def bounds(blob):
    p = np.concatenate(list(read(blob).values()))
    return p.min(0), p.max(0)


def spec(**kw):
    return sign_props.check_spec(kw)


print("(a) font")
for style in sign_font.STYLES:
    bad = []
    for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÜß0123456789":
        adv, parts = sign_font.strokes(c, style)
        pts = [p for s in parts for p in s]
        if not pts or not all(-.021 <= x <= adv + .021 and -.021 <= y <= 1.021 for x, y in pts):
            bad.append(c)
    check(f"{style}: 40 characters inside their cells", not bad, bad)
check("at least 20 glyphs", len(sign_font.GLYPHS) >= 20, len(sign_font.GLYPHS))

print("(b) broken")
hotel = sign_mesh.build(spec(text="HOTEL", size_m=[3, .9], broken=[3]))
off = [(c["index"], c["name"]) for c in hotel["chars"] if c["material"] == "neon_off"]
check("HOTEL [3] darkens the E only", off == [(3, "E")], off)
two = sign_mesh.build(spec(text="HOT\nEL", size_m=[3, 1.5], broken=[{"index": 3, "mode": "flicker"}]))
check("a line break does not count; mode flicker",
      [(c["name"], c["material"]) for c in two["chars"] if "flicker" in c["material"]] == [("E", "neon_flicker_0")],
      two["chars"])

print("(c) size, (d) tiers")
for form in sign_mesh.FORMS:
    for plate in ((None,) if form == "box" else sign_props.BACKPLATES):
        raw = {"text": "BAR", "glyphs": ["cup", "frame_round"], "form": form, "colors": ["#ff2fa8", "#20e0ff"],
               "size_m": [.7, 2.4] if form in ("blade", "vertical") else [3, .9]}
        if plate:
            raw["backplate"] = plate
        s = spec(**raw)
        b = sign_mesh.build(s)
        d = b["dims"]
        want = np.array([[-d["width_m"] / 2, 0, -d["depth_m"] / 2], [d["width_m"] / 2, d["height_m"], d["depth_m"] / 2]])
        good = all(np.abs(np.array(bounds(b[t])) - want).max() < 1e-4 for t in ("full", "low"))
        check(f"{form}/{plate}: both tiers fill exactly the box", good, [bounds(b[t]) for t in ("full", "low")])
        near, far = read(b["full"]), read(b["low"])
        check(f"{form}/{plate}: far tier lighter, same materials",
              b["tris"]["low"] < b["tris"]["full"] and set(near) == set(far), (b["tris"], set(near) ^ set(far)))
check("band dims", hotel["dims"] == {"width_m": 3.0, "height_m": .9, "depth_m": .12}, hotel["dims"])
blade = sign_mesh.build(spec(text="BAR", form="blade", size_m=[.7, 2.4]))
check("blade stands along z", (blade["dims"]["width_m"], blade["dims"]["depth_m"]) == (.16, .7), blade["dims"])
check("deterministic", sign_mesh.build(spec(text="HOTEL", size_m=[3, .9], broken=[3]))["full"] == hotel["full"])

print("(e) light")
light = hotel["light"]
check("points in front of the face, no halo", light["glow_m"] == 0
      and all(0 <= u <= 1 and 0 <= v <= 1 and w == 2 for u, v, w in light["points"]), light)
blade = sign_mesh.build(spec(text="BAR", form="blade", size_m=[.7, 2.4]))["light"]
check("a blade's light beyond its free edge", all(p[0] == .5 and p[2] == 1.25 for p in blade["points"]), blade)
check("colour, intensity, range, lamps",
      (light["color"], light["intensity"], light["range_m"], light.get("lamps")) == ("#ff2fa8", 4.5, 9.0, 2), light)
check("all dark = no light", sign_mesh.build(spec(text="AB", broken=[0, 1]))["light"] is None)

print("(f) refusals")
for raw, needle in (
        ({"text": "A" * 25}, "25 characters"), ({"text": "漢"}, "漢"), ({"glyphs": ["cat"]}, "cat"),
        ({"text": "A", "colors": ["pink"]}, "#rrggbb"), ({"text": "A", "size_m": [13, 1]}, "12"),
        ({"text": "HOTEL", "broken": [9]}, "0…4"), ({"text": "A", "form": "box", "broken": [0]}, "printed"),
        ({"text": "A", "form": "roof", "mount": "wall"}, "mount"), ({}, "needs"), ({"text": "A", "font": 1}, "font"),
        ({"text": "ABCDEFGHIJKLMNOPQRSTUVWX", "size_m": [.4, .2]}, "larger")):
    try:
        sign_props.check_spec(raw)
        check(f"refuses {needle}", False, raw)
    except ValueError as error:
        check(f"refuses {needle}", needle in str(error), str(error))

print("(g) store")
one = spec(text="ramen", size_m=[2, .6], flicker="neon")
record = sign_props.create("Ramen", [one, spec(text="ramen", size_m=[2, .6], flicker="neon", colors=["#20e0ff"])])
pid = next(p["id"] for p in props.list_props(read_only=True) if p["name"] == "Ramen")
entries = props._variant_list(props.read_sidecar(pid, read_only=True))
check("two variants with their colours", [e["sign"]["colors"][0] for e in entries] == ["#ff2fa8", "#20e0ff"], entries)
check("size is the built one", (entries[0]["width_m"], entries[0]["depth_m"], entries[0]["dims_estimated"])
      == (2.0, .12, False), entries[0])
check("both tiers selected", all(set(props.model_gallery(pid, i).tiers()) >= {"full", "low"} for i in (0, 1)))
check("generator sign", props._infer_variant_generator(entries[0]) == "sign")
check("light follows the flicker", props.variant_light(pid, 1)["flicker"] == "neon", props.variant_light(pid, 1))
check("an untouched light is automatic", sign_props.hand_light(pid, 0, one) == "auto", props.variant_light(pid, 0))

said = lambda: props.variant_description(props.read_sidecar(pid, read_only=True), 0)  # noqa: E731
sign_props.store(pid, 0, spec(text="soba", size_m=[2, .6]))
check("the automatic description follows a rebuild", '"soba"' in said() and "ramen" not in said(), said())
props.set_variant_description(pid, 0, "The old noodle bar's sign")
sign_props.store(pid, 0, one)
check("a written description stays", said() == "The old noodle bar's sign", said())

print("(h) blade reading direction")
b = read(sign_mesh.build(spec(text="AB", form="blade", size_m=[1.2, .8], colors=["#ff0000", "#00ff00"],
                              broken=[0]))["full"])
a, bb = b["neon_off"], b["neon_0"]
right = a[a[:, 0] > 0][:, 2].mean() > bb[bb[:, 0] > 0][:, 2].mean()
left = a[a[:, 0] < 0][:, 2].mean() < bb[bb[:, 0] < 0][:, 2].mean()
check("A before B on both sides", right and left, (right, left))

print("(j) winding")


def outward(blob):
    """{material: share of triangles whose winding agrees with the normals}."""
    size = struct.unpack("<I", blob[12:16])[0]
    doc, data = json.loads(blob[20:20 + size]), blob[28 + size:]

    def values(index, width):
        acc = doc["accessors"][index]
        kind = {5123: "<u2", 5125: "<u4", 5126: "<f4"}[acc["componentType"]]
        view = doc["bufferViews"][acc["bufferView"]]
        return np.frombuffer(data, kind, acc["count"] * width, view["byteOffset"]).reshape(-1, width)
    out = {}
    for prim in doc["meshes"][0]["primitives"]:
        p, n = (values(prim["attributes"][k], 3) for k in ("POSITION", "NORMAL"))
        f = values(prim["indices"], 1).reshape(-1, 3).astype(int)
        face = np.cross(p[f[:, 1]] - p[f[:, 0]], p[f[:, 2]] - p[f[:, 0]])
        out[doc["materials"][prim["material"]]["name"]] = float((np.einsum("ij,ij->i", face, n[f].mean(1)) >= -1e-12).mean())
    return out


for form in sign_mesh.FORMS:
    built = sign_mesh.build(spec(text="O8R", form=form, size_m=[1.2, 1.4], glyphs=["heart"]))
    for tier in ("full", "low"):
        shares = {m: v for m, v in outward(built[tier]).items() if m != "neon_metal"}
        check(f"{form} {tier}: outwards", all(v == 1 for v in shares.values()), shares)

print("(i) admin routes")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from app.core.auth_dependency import require_admin  # noqa: E402
from app.routes import prop_variants  # noqa: E402

api = FastAPI()
api.include_router(prop_variants.router)
api.dependency_overrides[require_admin] = lambda: {"username": "demo", "role": "admin"}
web = TestClient(api)
plain = props.create_prop(name="Plain board", source="upload", width_m=1, depth_m=1, height_m=1)["id"]
url = f"/world/props/{plain}/variants/0/sign"
got = web.get(url).json()
check("a plain variant: defaults, not built", got["built"] is False and got["spec"] == sign_props.DEFAULTS, got)
bar = {**got["spec"], "text": "BAR", "size_m": [1.5, .5]}
answer = web.put(url, json=bar)
check("PUT builds", answer.status_code == 200 and web.get(url).json()["built"] is True, answer.text)
entry = props._variant_list(props.read_sidecar(plain, read_only=True))[0]
check("the variant has the built size", (entry["width_m"], entry["height_m"]) == (1.5, .5), entry)
props.set_variant_light(plain, 0, {**props.variant_light(plain, 0), "intensity": 1.25})
web.put(url, json={**bar, "colors": ["#20e0ff"]})
check("a hand-set light survives", props.variant_light(plain, 0)["intensity"] == 1.25, props.variant_light(plain, 0))
answer = web.put(url, json={**bar, "size_m": [13, 1]})
check("a bad size is a 400 and changes nothing", answer.status_code == 400 and "size_m" in answer.text
      and sign_props.signs(plain)[0]["size_m"] == [1.5, .5], answer.text)
check("no such variant: 404", web.put(url.replace("/0/", "/9/"), json=bar).status_code == 404)

print("smoke_sign_mesh:", "PASS" if not failures else f"FAIL {failures}")
sys.exit(bool(failures))
