#!/usr/bin/env python3
"""The base body from sliders (stages 1 and 2 of docs/superpowers/specs/2026-12-22-body-sliders-design.md).

Usage:
    ./.venv/bin/python scripts/smoke_body_sliders.py

Runs against THROWAWAY storage and instance directories — no world, no hub, no server. It really builds two bodies
(refit worker + Blender, a few seconds each).

Expected, by hand from the spec:

[1] The catalogue: every slider key exists in the template's shape space; about 7 main and 30-odd detail sliders; the
    age slider starts at 0.667 (young adult). Values are refused, never clamped: age 0.6, an unknown key, 1.2 on a
    0..1 slider, a text, NaN. A detail of 0 is not stored.
[2] ``age_value``: 18 and 25 years -> 0.667; 90 -> 1.0; 57.5 (half way between 25 and 90) -> 0.667 + 0.333 / 2 = 0.8335
    -> 0.834 (rounded to 3 digits; 0.833 with binary rounding is accepted).
[3] Weight and muscle are uncoupled. For a man of 1.78 m the BMI (volume x 1.01 kg/l / height^2) grows with every
    weight step at EVERY muscle value, and the heaviest body is obese (BMI >= 30) at every muscle value — the raw
    space ends at about 25 with average muscles. At weight 0.5 ``mixed`` changes nothing (same bits).
[4] The preview: y up, soles on y = 0, height exactly the asked one (1e-4 m), triangle numbers inside the vertices.
[5] ``shape_body``: rest height exact (1e-6 m), centred and grounded, no self-intersection, volume within 2 % of the
    unposed shape, 52 joints with the arms level (T-pose: shoulder to elbow within 12 degrees of horizontal), legs
    straight down.
[6] The profile: no key -> picture; sliders saved -> ``uses_sliders``, a base signature "base" + 8 hex that differs from
    the picture's, changes with a value and with the height, not with the profile picture; back to the picture -> the old
    signature, the values kept. Age 17, "16 years", "16-17", "teen", "" and no age -> the save is refused with the
    reason, nothing stored; "30 years" and 18 are allowed. A slider body whose profile age is lowered to 17 afterwards
    is not shown any more: the character is back on the picture way (whose signature holds the new age).
[7] Plans: nothing stored -> reason "missing", one step "body from sliders" with 0 hub jobs, Run all kind "plain_body"
    without a full-body reference; no view can be rendered (the reason names the sliders).
[8] The build (``generate_base_model``, what Run all and the button call) stores ``model3d/<sig>.glb``: valid mixamo rig,
    52 joints + extension bones, sidecar ``base``, ``body_shape`` with the values, the template's topology_id; then
    nothing is due, the model reads current, its step list starts with the sliders and has no picture, mesher, face or
    rigger row, the serving chain gives it as "base", the Build plans no hub job. A changed
    value -> due again. An older ``template_version`` in the sidecar -> due with reason "template".
[8b] Both bodies stay stored: the picture body's files (front view with sidecar, model, unrigged source: 5 files, made
    by hand) survive the slider build and its collect; back on the picture way an explicit collect keeps the slider
    model; a slider body of OLDER values goes. The Figure tab's pending changes are empty with a built slider body, the
    Improvements roster leaves the character out, the World Dev gate needs no route for the build, and the presence
    check creates no directory.
[10] Stage 2: the build leaves four RGBA views (1536 px high, transparent corner, the figure equally tall in all four
    within 3 px) with sidecars and the unrigged A-pose body (valid static GLB); a missing view makes the step due; the
    skin is part of the signature and its values are refused, never clamped; no re-rig and no face cleanup takes the
    unrigged body; the collector judges both ways, so every file of both bodies survives a collect on either way.
[11] The own shapes: +1 on tip direction lifts, -1 lowers (>= 5 mm in the mean); buttocks height +-1 = LIFT_M 20 mm at
    most, >= 10 mm in the mean (half of it); spacing 14 mm at most, >= 7 mm in the mean, mirrored left and right; the rounding ones
    move 10 to 60 mm. Nothing below 0.6 m or above 1.42 m moves on a 1.68 m woman. The built body lifts by the same 20 mm. The chest
    is plain: only the skin within 20 mm of the two tips differs from the shape space, and no edge in there bends by more
    than 20 degrees (the detail of the shape space: 40 and more on a woman). No edge between two triangles bends
    by more than 40 degrees at any end of the own sliders and of the chest spacing (it was 61 to 145).
    The chest size grows evenly: every fifth of the slider's way moves the skin of the chest out by 0.8 to 1.2 of the mean step.
[12] Own templates: name trimmed and folded, the same name replaces, bad values refused, a broken file is never
    overwritten, delete answers False the second time.
[13] The way back (``shape_solve``): a slider body of known values is found again within 1.5 mm (median) and 5 mm in the limb
    lengths, gender and age as given, heavier than average like the body (0.52 or more; several sliders make a body
    heavier, so the single value is not expected back). The start body
    comes back with every slider within 0.1 of its start, and a waist of -0.7 comes back below -0.3. On its
    toes (3 cm more under the ankles, same total height) it keeps its head: no head or forehead slider beyond 0.15.
    With 3 cm of hair on the crown (``hair=True``) none goes beyond 0.2.
    Nose, chin, mouth and eyes set to half of their way and more come back with at least half and at most 1.3 of it.
    A chest size of 1.3 comes back between 1.1 and 1.45, 95 % of the skin within 3 mm. The nearest skin of a flat picture of tone 0.1 / 0.5 / 0.9 is that tone (0.06); a
    blue picture has none.
[9] Routes: PUT shape 200 (the skin alone keeps the sliders) / 400 (bad age) ; preview = 12 bytes per vertex and for the three eyeball rows; faces = 6 bytes per triangle.
[14] The head of a "picture body" (here: a dark, male slider body of 1.80 m, its unrigged mesh and its exact fit) on the
    slider body: head vertices keep their distances to each other (rigid, times body height / 1.80 m), vertices without
    head or neck weight keep their bits, no triangle crosses another. The texture on the head is the source's (its drawn
    skin within 12 of 255), the body has the head's colour (within 20: the tone varies over the body), the textured
    preview is the built surface (99 % of its vertices to 0.1 mm; the build moves only folds apart, and by less than 12 mm).
    The texture alone (``texture_only``): the sliders' own surface, the eye (up to 4 mm
    round the middle of an eye's opening) has the painted colours to the bit, 30 mm away it is the picture's; a third signature.
    The preview's eye openings are the built ones (``eye_stretch`` within 0.03), and the lids under a painted eye are no lighter
    than the head's own skin (red 90 of 255 at most 100), however light the tone slider stands (243).
    A pupil (a circle in its own right) is as wide as tall within 12 % on a body whose eyes stand wide open, where the paint for
    the reference shape is over 1.3 times taller than wide. Another head = another signature, no head = the
    old one; an unknown id or a path is refused; a save that does not name the head keeps it.
[15] The picture button: a conversion hands over exactly the sliders of the asked group (the ones the solve left at their
    start as that start), never gender or age; fit and solve run once for any number of groups.
[17] The outline from waist to thigh (half width per height on the fine surface, T = 1.70 m, woman, curvature smoothed over
    2.5 cm): with the flanks as the space gives them the default body turns with 4.0 /m at the waist's foot and hip
    circumference +1 with 7.2 /m; rounded, no build turns outward sharper than 5 /m (a radius of 20 cm), and no hip loses more
    than 1 cm of its width.
[16] Ready-made skins: faces and bodies for 2 genders x 3 ages x 3 origins at least, a face file covers texels of the head only, a
    body file the rest, plain where the shape is plain;
    worn, its median colour stays within 25 of 255 of the plain head's in the same tone, and the body keeps its bits. A
    description picks by gender, age and origin (28, pale -> young European; 45, japanese -> middle-aged Asian; 70, dark
    brown -> old African).
"""
import itertools
import json
import os
import sys
import time
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def built_now(name: str):
    """The base model now. The automatic Build after a save may publish the same body first; then this one is discarded as
    "stale", and a second call finds what is there."""
    from app.core import base_body
    result = base_body.generate_base_model(name)
    return base_body.generate_base_model(name) if result.get("status") == "stale" else result


def picture_head(name: str, check, refused) -> None:
    """[14] on the character of [8], whose slider body is built."""
    import tempfile
    import numpy as np
    from app.core import artefact_graph, base_body, body_from_picture, body_shape, garment_hair, model3d
    from app.core.template_fit import bake, head as head_mod, shape_body as sb, skin as skin_mod
    from app.models.character import get_character_profile
    with tempfile.TemporaryDirectory() as tmp:
        source = sb.shape_body(1.80, {"gender": 0.0, "weight": 0.7}, {"nose-hump-incr": 0.8, "chin-width-incr": 0.8})
        extras = bake.bake_body(None, source, Path(tmp) / "source.glb", skin={"tone": 0.9, "warmth": 0.2}, extras_dir=tmp)["extras"]
        wears = body_from_picture._head(name, get_character_profile(name), Path(extras["unrigged"]), source, "short hair")
    file = body_shape.head_path(name, wears["id"])
    before = base_body.base_signature(name)
    body_shape.save(name, "sliders", head_value={"id": wears["id"], "colour": "made up"})
    profile = get_character_profile(name)
    check("[14] the head is stored as its file says, another body is due", profile["body_shape"]["head"] == wears
          and base_body.base_signature(name) != before, str(profile["body_shape"].get("head")))
    check("[14] the hair in its mesh counts as the body's", garment_hair.body_hair_text(name, profile) == "short hair")
    check("[14] refused: a head that is not there, a path", all(refused(lambda i=i: body_shape.save(name, "sliders", head_value={"id": i}))
          for i in ("0" * 12, "../../world")))
    now, share = body_shape.values(profile), head_mod._share(sb.DEFAULT_TEMPLATE)[0]
    plain = sb.shape_body(body_shape.height_cm(profile) / 100.0, now["phenotypes"], now["details"])
    worn = head_mod.apply(plain, str(file))
    for pose in ("vertices_rest", "vertices_posed"):
        a, b, c = (getattr(x, pose) for x in (source, plain, worn))
        top, low = np.flatnonzero(share == 1.0), share == 0.0
        far = np.roll(top, len(top) // 2)
        off = np.abs(worn.height_m / 1.80 * np.linalg.norm(a[top] - a[far], axis=1) - np.linalg.norm(c[top] - c[far], axis=1)).max()
        check(f"[14] {pose}: the source's head, as tall as the body asks, the body below untouched", off < 1e-6
              and np.array_equal(b[low], c[low]) and low.mean() > 0.4, f"{off} {low.mean():.2f}")
    check("[14] no self-intersection", worn.metrics["self_intersections"] == {"si_tris_posed": 0, "si_tris_rest": 0},
          str(worn.metrics["self_intersections"]))
    height = body_shape.height_cm(profile) / 100.0
    # The textured preview is the built surface itself, vertex for vertex (the build only untangles a few folds).
    drawn_of, drawn_faces, places = body_shape._textured_mesh(sb.DEFAULT_TEMPLATE)
    for wish, built in ((wears, worn), ({**wears, "texture_only": True}, plain)):
        seen = np.frombuffer(body_shape.textured_preview_bytes(name, profile, now["phenotypes"], now["details"], wish), "<f4")
        seen = seen.reshape(-1, 3)[:, [0, 2, 1]] * [1, -1, 1]
        gap = np.linalg.norm(seen - built.vertices_posed[drawn_of], axis=1)
        check(f"[14] the preview is the built surface (texture only: {'texture_only' in wish})",
              np.percentile(gap, 99) < 1e-4 and gap.max() < 0.012, f"{1000 * np.percentile(gap, 99):.3f} / {1000 * gap.max():.1f} mm")
    blob = body_shape.textured_mesh_bytes(profile)
    count = np.frombuffer(blob[:8], "<u4")
    check("[14] its mesh: header, uint16 triangles, float32 places", len(blob) == 8 + 6 * count[1] + 8 * count[0]
          and count[1] == len(drawn_faces) and np.array_equal(places[drawn_faces], skin_mod.atlas()), str(count))
    result = built_now(name)
    path = model3d.find_model3d(name, base_body.base_signature(name))
    check("[14] built", result.get("ok") is True and path is not None
          and json.loads(path.with_suffix(".json").read_text())["body_shape"]["head"] == wears, str(result))
    from io import BytesIO
    from PIL import Image
    drawn = np.asarray(Image.open(BytesIO(head_mod.albedo_png(body_shape.skin(profile), str(file)))).convert("RGB"))[::-1].astype(float)
    rows, cols, texel, bodily = head_mod._texels(sb.DEFAULT_TEMPLATE)
    bodily = bodily.copy()
    bodily[rows, cols] = False
    on_head = np.median(drawn[rows, cols][texel > 0.999], axis=0)
    dark = np.median(skin_mod.albedo({"tone": 0.9, "warmth": 0.2})[::-1][rows, cols][texel > 0.999], axis=0)
    check("[14] the head brings its texture, the body its colour", np.abs(on_head - dark).max() <= 12
          and np.abs(np.median(drawn[bodily], axis=0) - on_head).max() <= 20,
          f"{on_head} {dark} {np.median(drawn[bodily], axis=0)}")
    artefact_graph.collect(name, explicit=True, reason="smoke")
    check("[14] the collector leaves the head", file.is_file())
    whole = base_body.base_signature(name)
    body_shape.save(name, "sliders", head_value={"id": wears["id"], "texture_only": True})
    alone = body_shape.head(get_character_profile(name))
    check("[14] the texture alone: a third body, no hair with it", alone == {**wears, "hair": "", "texture_only": True}
          and base_body.base_signature(name) not in (whole, before), str(alone))
    own = {"tone": 0.2, "eyes": "blue"}
    mixed, picture, drawn = (f(own)[::-1].astype(int) for f in (
        lambda s: head_mod.albedo(s, str(file), skin_mod.PLAIN_EYES), lambda s: head_mod.albedo(s, str(file)),
        lambda s: skin_mod.albedo(s, base=head_mod.load(str(file))["neck"] / 255.0)))
    from app.core import body_templates as bt
    tpl = bt.get_template(sb.DEFAULT_TEMPLATE)
    tx = skin_mod._texels(tpl.id, tpl.version, skin_mod.SIZE)
    at = tx["p"][tx["fill"]]
    middle = 0.5 * (tx["rims"].min(axis=1) + tx["rims"].max(axis=1))
    away = np.min([np.hypot(at[..., 0] - x, at[..., 2] - z) for x, z in middle], axis=0)
    face = (at[..., 1] < -0.085)
    iris, cheek = face & (away < 0.004), face & (away > 0.030)
    check("[14] the eyes stay painted, the skin round them is the picture's", iris.sum() > 1000
          and np.array_equal(mixed[iris], drawn[iris]) and np.array_equal(mixed[cheek], picture[cheek])
          and np.abs(mixed[iris] - picture[iris]).max() > 20, f"{iris.sum()} {cheek.sum()}")
    wide = sb.shape_body(1.70, {}, {"eye-height2-incr": 1.0, "eye-height1-incr": 1.0, "eye-height3-incr": 1.0}).vertices_posed
    stretch = skin_mod.eye_stretch(wide, tpl.id)
    tri, bary = skin_mod._raster(skin_mod.atlas(), skin_mod.SIZE)
    corners = wide[np.asarray(bt.load_arrays(tpl)["F"])[tri]]
    spot = corners[..., 0, :] + bary[..., :1] * (corners[..., 1, :] - corners[..., 0, :]) + bary[..., 1:] * (corners[..., 2, :] - corners[..., 0, :])
    ratios = []
    for eyes in (skin_mod.PLAIN_EYES, stretch):
        # the pupil: nearly black, 4 mm or less round the middle of the opening on the reference shape
        dark = (skin_mod.albedo({"eyes": "blue"}, eyes=eyes)[::-1].max(axis=2) < 14) & face & (away < 0.004) & (tri >= 0) & (at[..., 0] > 0)
        ratios.append(np.ptp(spot[dark][:, 2]) / np.ptp(spot[dark][:, 0]))
    check("[14] a pupil is round on wide open eyes", ratios[0] > 1.3 and abs(ratios[1] - 1.0) < 0.12, f"{ratios} {stretch}")
    for sliders in ({}, {"eye-height2-incr": 1.0, "head-scale-horiz-incr": 1.0}, {"eye-scale-incr": -0.8, "eye-corner1-up": 0.7}):
        a, b = (np.array(skin_mod.eye_stretch(v, tpl.id)) for v in (
            sb.preview().surface(*sb.clean_values({}, sliders), 1.70), sb.shape_body(1.70, {}, sliders).vertices_posed))
        check(f"[14] the preview's eyes are the built ones {sliders}", np.abs(a - b).max() <= 0.03, f"{a} {b}")
    # a dark head on light sliders: the lids round the painted eye are dark too
    dim = {**head_mod.load(str(file)), "neck": np.array([90.0, 60.0, 45.0], np.float32)}
    real_load = head_mod.load
    try:
        head_mod.load = lambda _path: dim
        lids = head_mod.albedo({"tone": 0.0}, str(file), skin_mod.PLAIN_EYES)[::-1].astype(float)
    finally:
        head_mod.load = real_load
    ring = face & (at[..., 2] < middle[:, 1].min() - 0.0042) & (at[..., 2] > middle[:, 1].min() - 0.0046) & (away < 0.0048) & (tri >= 0)
    check("[14] the lids of a painted eye have the head's colour", ring.sum() > 50 and np.median(lids[ring], axis=0)[0] <= 100,
          f"{ring.sum()} {np.median(lids[ring], axis=0)}")
    check("[14] the reference shape stretches nothing", skin_mod.eye_stretch(np.asarray(bt.load_arrays(tpl)["V0"]), tpl.id) == skin_mod.PLAIN_EYES)
    result = built_now(name)
    built = model3d.find_model3d(name, base_body.base_signature(name))
    check("[14] built with the texture alone", result.get("ok") is True and built is not None
          and json.loads(built.with_suffix(".json").read_text())["body_shape"]["head"].get("texture_only") is True, str(result))
    body_shape.save(name, "sliders", head_value={"id": wears["id"], "shape_only": True})
    profile = get_character_profile(name)
    shape = body_shape.head(profile)
    third = base_body.base_signature(name)
    check("[14] the shape alone: a body of its own, its hair stays", shape == {**wears, "shape_only": True}
          and third not in (whole, before), str(shape))
    args = (now["phenotypes"], now["details"])
    ready = next(iter(skin_mod.faces(tpl.id)))
    looks = [body_shape.texture_bytes(name, profile, *args, s, w) for s, w in (
        ({}, shape), ({"face": ready}, shape), ({}, {"id": wears["id"]}), ({"tone": 0.9}, shape))]
    check("[14] painted, ready-made, the picture's and a dark tone are four looks", len(set(looks)) == 4)
    check("[14] the shape alone has the picture's surface", body_shape.textured_preview_bytes(name, profile, *args, shape)
          == body_shape.textured_preview_bytes(name, profile, *args, {"id": wears["id"]})
          != body_shape.textured_preview_bytes(name, profile, *args))
    mixed, picture, drawn = (f[::-1].astype(int) for f in (
        head_mod.painted_albedo(own, str(file)), head_mod.albedo(own, str(file)), skin_mod.albedo(own)))
    ball = face & (away < 0.002) & (tri >= 0)      # inside the part of the eye that takes no tint (0.55 of the zone)
    check("[14] the shape alone: the eyes are the picture's, the cheeks painted", np.array_equal(mixed[ball], picture[ball])
          and np.array_equal(mixed[cheek], drawn[cheek]) and np.abs(mixed[cheek] - picture[cheek]).max() > 20)
    result = built_now(name)
    built = model3d.find_model3d(name, third)
    check("[14] built with the shape alone", result.get("ok") is True and built is not None
          and json.loads(built.with_suffix(".json").read_text())["body_shape"]["head"].get("shape_only") is True, str(result))
    body_shape.save(name, "sliders", head_value={"id": wears["id"]})
    body_shape.save(name, "sliders", now["phenotypes"], now["details"])
    check("[14] a save without a head keeps it", (body_shape.head(get_character_profile(name)) or {}).get("id") == wears["id"])
    body_shape.save(name, "sliders", head_value=None)
    check("[14] back to the sliders' head: the old body", base_body.base_signature(name) == before)


def flanks(check) -> None:
    """[17] the hip runs in one flow."""
    import numpy as np
    from scipy.ndimage import gaussian_filter1d
    from app.core import body_templates as bt
    from app.core.template_fit import shape_body as sb
    view = sb.preview()
    arrays = bt.load_arrays(view.template)
    names = [str(b) for b in arrays["bone_names"]]
    arms = np.asarray(arrays["W52"])[:, [i for i, b in enumerate(names) if "Arm" in b or "Hand" in b or "Shoulder" in b]].sum(axis=1)
    f = np.asarray(arrays["F"])
    f = f[(arms[f] < 0.3).all(axis=1)]
    a, b = np.unique(np.sort(np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1), axis=0).T

    def outline(details, smooth):
        ph, lc = view.params({"gender": 1.0, "age": 0.72}, details, 1.70)
        v = view.fine @ sb.own_shapes(view.raw(ph, lc), view.masks, details, view.plain[:1 + smooth])[view.order]
        v = v * (1.70 / np.ptp(v[:, 2]))
        v[:, 2] -= v[:, 2].min()
        heights, half = np.linspace(0.55, 1.14, 237), []
        for h in heights:
            cut = (v[a, 2] <= h) != (v[b, 2] <= h)
            t = (h - v[a[cut], 2]) / (v[b[cut], 2] - v[a[cut], 2])
            half.append((v[a[cut], 0] + t * (v[b[cut], 0] - v[a[cut], 0])).max())
        half = np.asarray(half)
        slope = np.gradient(gaussian_filter1d(half, 5), heights)
        hip = (heights > 0.76) & (heights < 1.0)
        return -(np.gradient(slope, heights) / (1 + slope ** 2) ** 1.5)[hip].min(), half[hip].max()

    rows = {k: (outline(d, 0), outline(d, 1)) for k, d in {
        "default": {}, "hip width": {"hip-scale-horiz-incr": 1.0}, "hip circumference": {"measure-hips-circ-incr": 1.0},
        "buttocks": {"buttocks-volume-incr": 1.0}, "waist": {"measure-waist-circ-incr": -1.0}}.items()}
    check("[17] no corner between waist and thigh", all(after[0] < 5.0 and after[0] < 0.75 * before[0] for before, after in rows.values())
          and rows["hip circumference"][0][0] > 6.0, str(rows))
    check("[17] the hip keeps its width", all(abs(after[1] - before[1]) < 0.005 for before, after in rows.values()), str(rows))


def share_of(head_mod, tx, template):
    """How much each covered texel belongs to the head."""
    import numpy as np
    rows, cols, share, _covered = head_mod._texels(template)
    out = np.zeros((2048, 2048))
    out[rows, cols] = share
    return out.ravel()[tx["at"]]


def ready_faces(check, refused) -> None:
    """[16] the ready-made faces of the template."""
    import numpy as np
    from PIL import Image
    from app.core import body_from_text, body_shape, body_templates as bt
    from app.core.template_fit import head as head_mod, shape_body as sb, skin as skin_mod
    from app.routes import figure as _figure  # noqa: F401 — the routes import what they need
    faces = skin_mod.faces(sb.DEFAULT_TEMPLATE)
    bodies, listed = skin_mod.bodies(sb.DEFAULT_TEMPLATE), skin_mod.catalog()
    wanted = {(g, a, o) for g in ("female", "male") for a in ("young", "middleage", "old") for o in ("african", "asian", "caucasian")}
    for kind, there in (("faces", faces), ("bodies", bodies)):
        check(f"[16] {kind}: one for every gender, age and origin, each with its little picture",
              wanted <= {(f["gender"], f["age"], f["origin"]) for f in there.values()} and set(there) == {f["id"] for f in listed[kind]}
              and all(skin_mod.thumb_path(kind, i).is_file() for i in there))
    check("[16] no picture outside the catalogue", skin_mod.thumb_path("faces", "../x") is None and skin_mod.thumb_path("..", "x") is None)
    rows, cols, share, covered = head_mod._texels(sb.DEFAULT_TEMPLATE)
    head = np.zeros((skin_mod.SIZE, skin_mod.SIZE), dtype=bool)
    head[rows[share > 0.0], cols[share > 0.0]] = True
    folder = bt.get_template(sb.DEFAULT_TEMPLATE).dir / "faces"
    covers = [np.asarray(Image.open(folder / f"{i}.webp"))[::-1, :, 3] > 0 for i in faces]
    check("[16] a face covers the head and nothing of the body", all(not (c & ~head).any() and c.sum() > 0.9 * head.sum() for c in covers))
    # every body skin is plain where the shape is: 0.034 m around the tips of the chest (the cage's own, on the reference
    # shape) no texel comes from the source: the middle 0.012 m have the colour of the skin 0.05 to 0.07 m away, within 0.12 of
    # the neck's colour (a tattoo or an old skin's shading runs through both)
    tpl = bt.get_template(sb.DEFAULT_TEMPLATE)
    tx, basis = skin_mod._texels(tpl.id, tpl.version, skin_mod.SIZE), bt.load_companion_arrays(tpl, "shape_basis.npz")
    tips = np.zeros(len(basis["V_cage_base"]))
    tips[sb.plain_chest(basis, sb.own_masks(basis)["breast"])[0]] = 1.0
    near = np.asarray(bt.load_arrays(tpl)["V0"])[sb.preview().fine @ tips > 0.5]
    tip = [np.abs(near[:, 0]).mean(), near[:, 1].mean(), near[:, 2].mean()]
    far = np.linalg.norm(np.column_stack([np.abs(tx["p"][:, 0]), tx["p"][:, 1:]]) - tip, axis=1)
    worst, torso = {}, np.flatnonzero(share_of(head_mod, tx, sb.DEFAULT_TEMPLATE) == 0.0)
    for i, row in bodies.items():
        image = np.asarray(Image.open(tpl.dir / "bodies" / f"{i}.webp"))[::-1].reshape(-1, 4)[tx["at"]]
        colour = image[:, :3] / np.asarray(row["neck"])
        around = np.median(colour[(far > 0.05) & (far < 0.07)], axis=0)
        inner = np.median(colour[far < 0.012], axis=0)
        worst[i] = float(np.abs(inner - around).max()) if (image[torso, 3] == 255).all() else 9.0
    check("[16] a body skin covers the body and is plain at the chest", max(worst.values()) < 0.12,
          str(sorted(worst.items(), key=lambda kv: -kv[1])[:4]))
    drawn = skin_mod.albedo({"tone": 0.6, "body": "young_caucasian_female_freckles"})[::-1].astype(int)
    whole = skin_mod.albedo({"tone": 0.6})[::-1].astype(int)
    only = np.zeros((skin_mod.SIZE, skin_mod.SIZE), dtype=bool)
    only[rows[share > 0.99], cols[share > 0.99]] = True
    check("[16] a body skin leaves the head alone and keeps the tone", np.abs(drawn[only] - whole[only]).max() <= 1
          and np.abs(np.median(drawn[covered & ~head], axis=0) - np.median(whole[covered & ~head], axis=0)).max() < 25)
    check("[16] unknown and unworn faces", refused(lambda: skin_mod.clean({"face": "../x"})) and "face" not in skin_mod.clean({"face": ""}))
    plain = skin_mod.albedo({"tone": 0.6})[::-1].astype(int)
    worn = skin_mod.albedo({"tone": 0.6, "face": "young_caucasian_female"})[::-1].astype(int)
    on = np.zeros_like(head)
    on[rows[share > 0.99], cols[share > 0.99]] = True
    off = np.abs(np.median(worn[on], axis=0) - np.median(plain[on], axis=0)).max()
    check("[16] in the skin tone asked for, the body to the bit", off < 25 and np.array_equal(worn[covered & ~head], plain[covered & ~head])
          and np.abs(worn[on] - plain[on]).mean() > 3, f"{off}")
    profile = {"gender": "female", "age": 30, "height": 170, "body_shape": {"source": "sliders", "phenotypes": {}, "details": {}, "skin": {}}}
    other = {**profile, "body_shape": {**profile["body_shape"], "skin": {"face": "young_asian_female"}}}
    gone = {**profile, "body_shape": {**profile["body_shape"], "skin": {"tone": 0.7, "face": "gone", "body": "gone"}}}
    check("[16] a face that is gone takes only itself along", body_shape.skin(gone) == skin_mod.clean({"tone": 0.7}))
    check("[16] another face is another body", body_shape.identity(profile) != body_shape.identity(other))
    told = [body_from_text.describe({"gender": g, "age": a, "character_appearance": text})["skin"]["face"] for g, a, text in (
        ("female", 28, "pale skin"), ("male", 45, "a japanese man"), ("male", 70, "dark brown skin"))]
    check("[16] a described person gets the fitting one", told == ["young_caucasian_female", "middleage_asian_male", "old_african_male"], str(told))
    sent = body_shape.texture_bytes("nobody", other, {}, {}, {"face": "young_asian_female"})
    seen = body_shape.textured_preview_bytes("nobody", other, {}, {})
    check("[16] the preview without a picture's head", sent[:2] == b"\xff\xd8" and len(seen) == 12 * len(body_shape._textured_mesh(sb.DEFAULT_TEMPLATE)[2]))


def one_group(check, refused) -> None:
    """[15] ``body_from_picture.convert`` with a fit and a solve that only count their calls."""
    import tempfile
    from types import SimpleNamespace
    from app.core import body_from_picture as bfp, refit_pool
    from app.core.template_fit import shape_body as sb
    calls, real, real_head = [], refit_pool.run, bfp._head
    solved = {"phenotypes": {"gender": 0.3, "age": 0.8, "weight": 0.7, "cupsize": 0.9}, "details": {"chin-width-incr": 0.4},
              "accuracy": {}, "steps": 1}
    profile = {"gender": "female", "age": 30, "height": 170}
    with tempfile.NamedTemporaryFile(suffix=".glb") as mesh:
        try:
            # a build of an earlier section may still run in the background: its jobs go their own way
            refit_pool.run = lambda job, *a, **k: real(job, *a, **k) if job not in (bfp._fit_job, bfp._solve_job) else (
                calls.append(job.__name__), SimpleNamespace(vertices_rest=None) if job is bfp._fit_job else solved)[1]
            body, chest, mouth = (bfp.convert("nobody", profile, "none", Path(mesh.name), g, {"gender": 1.0, "age": 0.72}) for g in ("body", "chest", "mouth"))
            bfp._head = lambda *a, **k: {"id": "0" * 12}
            texture = bfp.convert("nobody", profile, "none", Path(mesh.name), bfp.OWN_TEXTURE, {"gender": 1.0, "age": 0.72})
            whole, own = (bfp.convert("nobody", profile, "none", Path(mesh.name), g, {"gender": 1.0, "age": 0.72}) for g in ("head", bfp.OWN_HEAD))
        finally:
            refit_pool.run, bfp._head = real, real_head
            bfp._made.clear()
    keys = {g: {s.key for s in sb.SLIDERS if s.group == g} for g in ("body", "chest", "mouth")}
    check("[15] only the open group, every slider of it", set(chest["phenotypes"]) | set(chest["details"]) == keys["chest"]
          and set(mouth["phenotypes"]) | set(mouth["details"]) == keys["mouth"] and chest["phenotypes"]["cupsize"] == 0.9
          and mouth["details"]["chin-width-incr"] == 0.4 and mouth["details"]["mouth-trans-up"] == 0.0, str((chest, mouth)))
    face = {s.key for s in sb.SLIDERS if s.group in ("head", "eyes", "nose", "mouth")}
    check("[15] Head brings the whole face, eyes to chin", set(whole["phenotypes"]) | set(whole["details"]) == face
          and whole["details"]["chin-width-incr"] == 0.4 and "head" not in whole, str(whole))
    check("[15] the picture's own head brings the face sliders too", own == {**whole, "head": {"id": "0" * 12}}, str(own))
    check("[15] its texture alone moves no slider", texture == {"head": {"id": "0" * 12}}, str(texture))
    check("[15] gender and age are never taken", set(body["phenotypes"]) == keys["body"] - {"gender", "age"}
          and body["phenotypes"]["weight"] == 0.7, str(body))
    check("[15] the second group costs nothing", calls == ["_fit_job", "_solve_job"], str(calls))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="smoke_body_sliders_"))
    os.environ["STORAGE_DIR"], os.environ["INSTANCE_DIR"] = str(tmp / "world"), str(tmp / "instance")
    from app.core import paths
    paths.init(str(tmp / "world"))
    paths.init_instance(str(tmp / "instance"))
    from app.core import config, db
    config.load(tmp / "world" / "config.json")
    db.init_schema()

    import numpy as np
    from app.core import base_body, body_shape, figure_build, model3d, model_overview
    from app.core.template_fit import shape_body as sb
    from app.models.character import get_character_profile, save_character_profile

    fails = []

    def check(label, ok, detail=""):
        print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  — {detail}" if detail and not ok else ""))
        if not ok:
            fails.append(label)

    def refused(call, word=""):
        try:
            call()
        except ValueError as e:
            return word.lower() in str(e).lower()
        return False

    # [1]
    preview = sb.preview()
    known = set(preview.phenotypes) | set(preview.details) | set(sb.OWN_SHAPES)
    check("[1] every slider exists in the shape space", {s.key for s in sb.SLIDERS} <= known)
    check("[1] slider keys are unique", len({s.key for s in sb.SLIDERS}) == len(sb.SLIDERS))
    check("[1] age starts at a young adult", next(s for s in sb.SLIDERS if s.key == "age").min == 0.667)
    for name, bad in (("age below adult", {"age": 0.6}), ("unknown key", {"height": 0.5}), ("above the range", {"weight": 1.2}),
                      ("text", {"weight": "x"}), ("NaN", {"weight": float("nan")})):
        check(f"[1] refused: {name}", refused(lambda b=bad: sb.clean_values(b, {})))
    check("[1] refused: a phenotype among the details", refused(lambda: sb.clean_values({}, {"weight": 0.5})))
    check("[1] a detail of 0 is not stored", sb.clean_values({}, {"nose-hump-incr": 0, "chin-width-incr": 0.25})[1]
          == {"chin-width-incr": 0.25})
    groups = [g for g, _label in sb.GROUPS]
    order = [groups.index(s.group) for s in sb.SLIDERS]
    runs = [k for k, _ in itertools.groupby((s.group, s.section) for s in sb.SLIDERS)]
    check("[1] groups in their order, every section in one piece", order == sorted(order) and len(runs) == len(set(runs)),
          str(runs))
    # [2]
    check("[2] age years", [sb.age_value(18), sb.age_value(25), sb.age_value(90)] == [0.667, 0.667, 1.0]
          and abs(sb.age_value(57.5) - 0.8335) <= 0.0006, str(sb.age_value(57.5)))

    # [3]
    def bmi(weight, muscle):
        x = preview.positions({"gender": 0.0, "age": 0.72, "weight": weight, "muscle": muscle}, {}, 1.78).astype(float)
        a, b, c = (x[preview.tris[:, k].astype(int)] for k in range(3))
        return abs(np.einsum("ij,ij->", a, np.cross(b, c))) / 6.0 * 1000.0 * 1.01 / 1.78 ** 2

    table = {m: [bmi(w, m) for w in (0.0, 0.25, 0.5, 0.75, 1.0)] for m in (0.0, 0.25, 0.5, 0.75, 1.0)}
    text = json.dumps({m: [round(v, 1) for v in row] for m, row in table.items()})
    check("[3] heavier at every weight step", all(np.all(np.diff(row) > 0) for row in table.values()), text)
    check("[3] obese at full weight for every muscle value", all(row[-1] >= 30 for row in table.values()), text)
    from app.core.template_fit.shape_init import phenotype_weights_and_jac
    ph = np.full(len(preview.phenotypes), 0.5)
    ph[preview.phenotypes.index("muscle")] = 0.3
    check("[3] the middle of the weight slider is untouched",
          np.array_equal(preview._weights(ph), phenotype_weights_and_jac(ph, preview.small)[0].astype(np.float32)))
    # [4]
    pos = preview.positions({"gender": 1.0}, {"nose-hump-incr": 0.5}, 1.66)
    check("[4] preview height, soles, triangles", abs(np.ptp(pos[:, 1]) - 1.66) < 1e-4 and abs(pos[:, 1].min()) < 1e-6
          and int(preview.tris.max()) < len(pos))
    left, right, (radius, *_rest) = pos[-3:]
    check("[4] the eyeballs sit behind the lids on both sides", 0.02 < left[0] < 0.045 and abs(left[0] + right[0]) < 1e-3
          and 0.011 < radius < 0.018 and 0.9 * 1.66 < left[1] < 0.96 * 1.66 and left[2] + radius < pos[:-3, 2].max())
    # [11] the own shapes: left x > 0; the preview is y up, facing +z
    woman, zero = {"gender": 1.0, "cupsize": 0.7}, preview.positions({"gender": 1.0, "cupsize": 0.7}, {}, 1.68).astype(float)[:-3]
    crossed = sb._crossings(preview.tris.astype(np.int64), zero)
    for key, value, axis, least in ((sb.BREAST_TILT, 1.0, 1, 0.005), (sb.BREAST_TILT, -1.0, 1, -0.005),
                                    (sb.BUTTOCKS_UP, 1.0, 1, 0.010), (sb.BUTTOCKS_UP, -1.0, 1, -0.010),
                                    (sb.BUTTOCKS_GAP, 1.0, 0, 0.007), (sb.BUTTOCKS_GAP, -1.0, 0, -0.007),
                                    (sb.BREAST_ROUND, 1.0, None, 0.010), (sb.BUTTOCKS_ROUND, 1.0, None, 0.010)):
        moved = preview.positions(woman, {key: value}, 1.68).astype(float)[:-3]
        d = moved - zero
        d -= np.median(d[zero[:, 1] < 0.6], axis=0)   # the body is centred on its depth, which the shape may change
        size = np.linalg.norm(d, axis=1)
        left = (size > 0.2 * size.max()) & (zero[:, 0] > 0)
        right = (size > 0.2 * size.max()) & (zero[:, 0] < 0)
        if axis is None:
            ok = least <= size.max() <= 0.06
        else:
            mean, other = float(d[left, axis].mean()), float(d[right, axis].mean())
            mirrored = abs(mean - (-other if axis == 0 else other)) < 0.002
            ok = mean * np.sign(least) >= abs(least) and mirrored
        middle = np.abs(zero[:, 0]) < 1e-5
        ok = ok and np.abs(moved[middle, 0]).max() < 1e-5   # the middle stays in the middle
        check(f"[11] {key} {value:+.0f} moves its part alone and both sides alike",
              ok and size[(zero[:, 1] < 0.6) | (zero[:, 1] > 1.42)].max() < 1e-4
              and sb._crossings(preview.tris.astype(np.int64), moved) <= crossed + 60, f"{size.max():.3f}")
    faces = preview.tris.astype(int)

    def normals(x):
        return np.cross(x[faces[:, 1]] - x[faces[:, 0]], x[faces[:, 2]] - x[faces[:, 0]])

    edges = {}
    for f, tri in enumerate(faces):
        for a, b in ((0, 1), (1, 2), (2, 0)):
            edges.setdefault((min(tri[a], tri[b]), max(tri[a], tri[b])), []).append(f)
    pairs = np.array([(*k, *v) for k, v in edges.items() if len(v) == 2])
    pairs = pairs[np.linalg.norm(zero[pairs[:, 0]] - zero[pairs[:, 1]], axis=1) > 0.004]

    def bend(x):
        n = normals(x)
        n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-15
        return np.degrees(np.arccos(np.clip((n[pairs[:, 2]] * n[pairs[:, 3]]).sum(axis=1), -1, 1)))

    worst = {}
    for s in sb.SLIDERS:
        if s.key in sb.OWN_SHAPES or s.key == "breast-dist-incr":
            for v in {s.min, s.max} - {0.0}:
                worst[f"{s.key} {v}"] = round(float((bend(preview.positions(woman, {s.key: v}, 1.68)[:-3].astype(float)) - bend(zero)).max()))
    check("[11] no crease at the ends of the shapes", max(worst.values()) <= 40, str(worst))
    size = next(s for s in sb.SLIDERS if s.key == "cupsize")
    flat = preview.positions({"gender": 1.0, "cupsize": 0.0}, {}, 1.68)[:-3].astype(float)
    on = np.abs(preview.masks["breast"])[faces].mean(axis=1) > 0.02
    out = [500.0 * float(((x - flat)[faces].mean(axis=1) * normals(flat)).sum(axis=1)[on].sum())
              for x in (preview.positions({"gender": 1.0, "cupsize": c}, {}, 1.68)[:-3].astype(float) for c in size.scale)]
    steps = np.diff(out) / np.diff(out).mean()
    check("[11] the chest size grows evenly and to 1.5", size.max == 1.5 and 0.8 <= steps.min() and steps.max() <= 1.2, str(np.round(steps, 2)))
    drawn, smooth, inner = {}, preview.plain, np.isin(np.arange(len(zero)), preview.plain[0][0])
    within = inner[pairs[:, 0]] & inner[pairs[:, 1]]
    for who, values in (("woman", woman), ("large", {"gender": 1.0, "cupsize": 1.0}), ("man", {"gender": 0.0, "muscle": 0.8})):
        x = preview.positions(values, {}, 1.75)[:-3].astype(float)
        preview.plain = smooth[1:]
        before = preview.positions(values, {}, 1.75)[:-3].astype(float)
        preview.plain = smooth
        drawn[who] = (np.array_equal(x[~inner], before[~inner]), *(round(float(bend(v)[within].max())) for v in (x, before)))
    check("[11] the chest is plain", 80 <= inner.sum() <= 140 and drawn["woman"][2] >= 40
          and all(same and now <= 20 for same, now, _old in drawn.values()), str(drawn))
    old = sb.clean_values({}, {"breast-dist-incr": -0.9}, saved=True)[1]
    check("[11] a saved value beyond a narrowed range counts as its end", old == {"breast-dist-incr": -0.35}
          and refused(lambda: sb.clean_values({}, {"breast-dist-incr": -0.9})), str(old))
    check("[11] an adding shape has no negative side", refused(lambda: sb.clean_values({}, {sb.BREAST_ROUND: -0.5})))
    built = sb.shape_body(1.68, woman, {sb.BUTTOCKS_UP: 1.0}).vertices_posed - sb.shape_body(1.68, woman, {}).vertices_posed
    check("[11] the built body has the same shape as the preview", 0.014 <= built[:, 2].max() <= 0.022, f"{built[:, 2].max():.3f}")
    # [12] own templates
    from app.core import body_presets
    look = {"tone": 0.4, "eyes": "green"}
    first = body_presets.save_preset("  My   build ", {"weight": 0.7}, {sb.BUTTOCKS_ROUND: 0.5}, look)
    check("[12] a template keeps sliders and skin", first["name"] == "My build" and first["phenotypes"]["weight"] == 0.7
          and first["details"] == {sb.BUTTOCKS_ROUND: 0.5} and first["skin"]["eyes"] == "green", str(first))
    again = body_presets.save_preset("my build", {"weight": 0.2}, {}, look)
    check("[12] the same name replaces it", again["id"] == first["id"] and len(body_presets.list_presets()) == 1)
    check("[12] refused: no name, bad values", refused(lambda: body_presets.save_preset(" ", {}, {}, look), "name")
          and refused(lambda: body_presets.save_preset("x", {"age": 0.1}, {}, look)) and len(body_presets.list_presets()) == 1)
    store = tmp / "instance" / "body_presets.json"
    kept = store.read_text()
    store.write_text("{broken")
    check("[12] an unreadable file is never overwritten", body_presets.list_presets() == []
          and refused(lambda: body_presets.save_preset("y", {}, {}, look)) and store.read_text() == "{broken")
    store.write_text(kept)
    check("[12] delete", body_presets.delete_preset(first["id"]) and not body_presets.delete_preset(first["id"])
          and body_presets.list_presets() == [])
    # [13] back to the sliders
    from app.core.template_fit import shape_solve, skin as skin_mod
    asked = {"measure-lowerleg-height-incr": 0.6, "measure-shoulder-dist-incr": 0.5, "nose-scale-depth-incr": 0.6}
    known_body = sb.shape_body(1.74, {"gender": 1.0, "age": 0.72, "weight": 0.75}, asked)
    solved = shape_solve.solve_sliders(known_body.vertices_rest, 1.74, 1.0, 0.72)
    check("[13] a known slider body is found again", solved["accuracy"]["surface_p50_mm"] <= 1.5
          and solved["accuracy"]["lengths_max_mm"] <= 5.0 and solved["phenotypes"]["weight"] > 0.52
          and solved["phenotypes"]["gender"] == 1.0 and solved["phenotypes"]["age"] == 0.72, str(solved))
    plain = shape_solve.solve_sliders(sb.shape_body(1.74, {"gender": 1.0, "age": 0.72}, {}).vertices_rest, 1.74, 1.0, 0.72)
    start = {s.key: s.default for s in sb.SLIDERS}
    far = {k: v for k, v in {**plain["phenotypes"], **plain["details"]}.items()
           if k not in ("gender", "age") and abs(v - start[k]) > 0.1}
    check("[13] the start body stays the start body", not far, str(far))
    face = {"nose-scale-depth-incr": 0.6, "chin-width-incr": 0.6, "mouth-scale-horiz-incr": -0.5, "eye-scale-incr": 0.5}
    seen = shape_solve.solve_sliders(sb.shape_body(1.74, {"gender": 1.0, "age": 0.72, "weight": 0.6}, face).vertices_rest, 1.74, 1.0, 0.72)["details"]
    check("[13] a face is found again", all(0.5 * abs(v) <= seen.get(k, 0.0) * np.sign(v) <= 1.3 * abs(v) for k, v in face.items()), str(seen))
    large = shape_solve.solve_sliders(sb.shape_body(1.70, {"gender": 1.0, "age": 0.72, "cupsize": 1.3}, {}).vertices_rest, 1.70, 1.0, 0.72)
    check("[13] a chest size above 1 is found again", 1.1 <= large["phenotypes"]["cupsize"] <= 1.45
          and large["accuracy"]["surface_p95_mm"] <= 3.0, str(large["accuracy"]))
    # the same known body with 3 cm of hair on it, made 1.74 m tall with the hair
    wig = sb.shape_body(1.74, {"gender": 1.0, "age": 0.72}, {}).vertices_rest.copy()
    crown = wig[:, 2] > 1.68
    wig[crown, 2] += 0.03 * np.clip((wig[crown, 2] - 1.68) / 0.03, 0, 1)
    hairy = shape_solve.solve_sliders(wig * 1.74 / 1.77, 1.74, 1.0, 0.72, hair=True)["details"]
    head = {k: v for k, v in hairy.items() if k.startswith(("forehead", "head"))}
    check("[13] hair is no skull", all(abs(v) <= 0.2 for v in head.values()), str(head))
    # the same body on its toes: 3 cm more under the ankles, then made 1.74 m again
    flat = sb.shape_body(1.74, {"gender": 1.0, "age": 0.72}, {}).vertices_rest
    toes = flat.copy()
    toes[:, 2] = np.where(flat[:, 2] < 0.1, flat[:, 2] * 1.3, flat[:, 2] + 0.03) * 1.74 / 1.77
    lifted = shape_solve.solve_sliders(toes, 1.74, 1.0, 0.72)["details"]
    head = {k: v for k, v in lifted.items() if k.startswith(("forehead", "head"))}
    check("[13] lifted heels do not stretch the head", all(abs(v) <= 0.15 for v in head.values()), str(head))
    low = shape_solve.solve_sliders(sb.shape_body(1.74, {"gender": 0.0, "age": 0.72},
                                                  {"measure-waist-circ-incr": -0.7}).vertices_rest, 1.74, 0.0, 0.72)
    check("[13] a slider below 0 is found below 0", low["details"].get("measure-waist-circ-incr", 0.0) < -0.3, str(low))
    from PIL import Image as _Image
    seen = [skin_mod.nearest(_Image.new("RGBA", (40, 40), tuple(int(round(255 * c)) for c in skin_mod.tone_colour(t, w)) + (255,)))
            for t, w in ((0.1, 0.3), (0.5, 0.5), (0.9, 0.8))]
    check("[13] the skin of a picture", all(abs(s["tone"] - t) <= 0.06 for s, t in zip(seen, (0.1, 0.5, 0.9)))
          and skin_mod.nearest(_Image.new("RGBA", (40, 40), (90, 90, 200, 255))) == {}, str(seen))
    # [5]
    values = {"gender": 0.0, "age": 0.8, "weight": 0.9, "muscle": 0.4}
    fit = sb.shape_body(1.81, values, {"measure-shoulder-dist-incr": 0.6})
    x, joint = fit.vertices_rest, {n.split(":")[1]: fit.joints[i] for i, n in enumerate(fit.bone_names)}
    lo, hi = x.min(axis=0), x.max(axis=0)
    check("[5] exact height, centred, grounded", abs(hi[2] - lo[2] - 1.81) < 1e-6 and abs(lo[2]) < 1e-6
          and abs(lo[0] + hi[0]) < 1e-3 and abs(lo[1] + hi[1]) < 1e-3, f"{lo} {hi}")
    check("[5] no self-intersection", fit.metrics["self_intersections"]["si_tris_rest"] == 0)
    v = fit.metrics["volumes_liters"]
    check("[5] volume kept", abs(v["fit_rest_l"] / v["fit_posed_l"] - 1) < 0.02, str(v))
    for side in ("Left", "Right"):
        arm, leg = joint[side + "ForeArm"] - joint[side + "Arm"], joint[side + "Leg"] - joint[side + "UpLeg"]
        check(f"[5] {side.lower()} arm level, leg down",
              abs(np.degrees(np.arcsin(arm[2] / np.linalg.norm(arm)))) < 12 and -leg[2] / np.linalg.norm(leg) > 0.98,
              f"{arm} {leg}")

    # [6]
    name = "Demo"
    check("[6] the character is created", save_character_profile(
        name, {"name": name, "template": "human-default", "gender": "female", "age": 30, "height": 172}, create_new=True))
    picture_sig = base_body.base_signature(name)
    check("[6] no key: the picture", not body_shape.uses_sliders(get_character_profile(name)))
    info = body_shape.save(name, "sliders")
    first = base_body.base_signature(name)
    check("[6] start values from the profile", info["phenotypes"]["gender"] == 1.0
          and info["phenotypes"]["age"] == sb.age_value(30) and info["height_cm"] == 172)
    check("[6] an own signature", first != picture_sig and base_body.is_base_signature(first), first)
    body_shape.save(name, "sliders", {**info["phenotypes"], "weight": 0.7}, {})
    second = base_body.base_signature(name)
    profile = get_character_profile(name)
    taller = base_body.base_signature(name, profile={**profile, "height": 173})
    other_picture = base_body.base_signature(name, profile={**profile, "profile_image": "other.png"})
    check("[6] a value and the height change it, the picture does not", len({first, second, taller}) == 3
          and other_picture == second)
    body_shape.save(name, "picture")
    check("[6] back to the picture: the old signature, the values kept", base_body.base_signature(name) == picture_sig
          and body_shape.values(get_character_profile(name))["phenotypes"]["weight"] == 0.7)
    young = "Demo Young"
    save_character_profile(young, {"name": young, "template": "human-default", "age": 17, "height": 170}, create_new=True)
    check("[6] under 18: refused, nothing stored", refused(lambda: body_shape.save(young, "sliders"), "adult")
          and body_shape.PROFILE_KEY not in get_character_profile(young))
    for age, ok in (("16 years", False), ("16-17", False), ("17,5", False), ("teen", False), ("nan", False), ("", False),
                    (None, False), (18, True), ("30 years", True)):
        check(f"[6] age {age!r}: {'allowed' if ok else 'refused'}", (body_shape.refusal({"age": age}) == "") is ok)
    check("[6] under 18: no preview", refused(lambda: body_shape.preview_bytes({"age": "17"}, {}, {}), "adult"))

    # [8b] the picture body, stored before the sliders are tried
    from app.core.model_refs import get_model_refs_dir
    from app.models.character import get_character_dir
    refs, models = get_model_refs_dir(name), model3d.get_model3d_dir(name)
    (models / "unrigged").mkdir(parents=True, exist_ok=True)
    picture_files = [refs / f"tpose_{picture_sig}.png", refs / f"tpose_{picture_sig}.json", models / f"{picture_sig}.glb",
                     models / f"{picture_sig}.json", models / "unrigged" / f"{picture_sig}.glb"]
    for file in picture_files:
        file.write_text(json.dumps({"base": True, "base_identity": picture_sig}) if file.suffix == ".json" else "x")
        os.utime(file, (1.6e9, 1.6e9))   # past the collector's grace window

    # [7]
    body_shape.save(name, "sliders")
    plan = base_body.base_refresh_plan(name, missing=True)
    check("[7] missing: the model alone", (plan["views"], plan["model"], plan["reason"]) == ([], True, "missing"), str(plan))
    run_all = figure_build.base_run_all(name)
    check("[7] Run all: one local step", (run_all["kind"], run_all["steps"], run_all["hub_jobs"]) ==
          ("plain_body", [{"name": "body from sliders", "jobs": 0}], 0), str(run_all))
    check("[7] no views to render", refused(lambda: base_body.check_renderable(name), "sliders"))
    check("[7] the idle refresh leaves it alone", base_body.base_refresh_plan(name)["model"] is False)

    # [8]
    result = built_now(name)
    check("[8] built", result.get("ok") is True, str(result))
    path = model3d.find_model3d(name, second)
    check("[8b] the picture body survives the slider build", all(f.is_file() for f in picture_files),
          str([f.name for f in picture_files if not f.is_file()]))
    from app.core import body_templates
    from app.core.model_validate import validate_glb
    if path is not None:
        meta = json.loads(path.with_suffix(".json").read_text())
        from app.core.extension_rig import extension_bone_names
        valid = validate_glb(path.read_bytes(), extension_names=extension_bone_names(name))
        check("[8] a valid mixamo GLB", valid["ok"] and valid["rig"] == "mixamo", str(valid.get("errors")))
        template = body_templates.get_template(sb.DEFAULT_TEMPLATE)
        check("[8] the sidecar", meta.get("base") is True and meta["body_shape"]["phenotypes"]["weight"] == 0.7
              and meta.get("topology_id") == template.topology_id and meta.get("template_version") == template.version
              and abs(meta["rig_metrics"]["height_m"] - 1.72) < 1e-9)
        check("[8] nothing due", base_body.base_refresh_plan(name, missing=True)["reason"] == ""
              and figure_build.base_run_all(name)["kind"] in ("", "collision"), str(figure_build.base_run_all(name)))
        check("[8] current", (model_overview.base_model_overview(name, second) or {}).get("freshness", {}).get("state")
              == model_overview.CURRENT)
        steps = [s["id"] for s in model_overview.base_model_overview(name, second)["steps"]]
        check("[8] the steps name only what ran", steps[0] == "body_shape"
              and not {"hand_gate", "mesh", "face_cleanup", "face_retexture", "rig", "mesh_repair"} & set(steps), str(steps))
        check("[8] served as the plain body", model3d.find_model3d_serving(name) == (path, "base"))
        check("[8] a Build plans no hub job", sum(s.jobs or 0 for s in figure_build.plan(name)) == 0,
              str(figure_build.plan(name)))
        from app.core import artefact_graph, figure, world_dev_media
        from app.core.improvements.types import subjects
        check("[8b] no pending change", figure.pending_changes(name) == [], str(figure.pending_changes(name)))
        check("[8b] off the Improvements roster", name not in sum(subjects.pipeline_roster(), []))
        # [10]
        from PIL import Image
        from app.core import view_facing
        from app.core.model_validate import validate_static_glb
        views = {v: refs / f"tpose{'' if v == 'front' else '_' + v}_{second}.png" for v in body_shape.VIEWS}
        slider_files = [path, path.with_suffix(".json"), models / "unrigged" / path.name, *views.values(),
                        *(f.with_suffix(".json") for f in views.values())]
        check("[10] four views with sidecars, the unrigged body", all(f.is_file() for f in slider_files),
              str([f.name for f in slider_files if not f.is_file()]))
        sizes = {v: Image.open(f) for v, f in views.items()}
        check("[10] cut-outs of one height", all(i.mode == "RGBA" and i.height == 1536 and i.getpixel((0, 0))[3] == 0
                                                  for i in sizes.values()), str({v: i.size for v, i in sizes.items()}))
        spans = {v: (lambda b: b[3] - b[1])(i.getchannel("A").getbbox()) for v, i in sizes.items()}
        check("[10] one scale", max(spans.values()) - min(spans.values()) <= 3, str(spans))
        static = validate_static_glb((models / "unrigged" / path.name).read_bytes())
        check("[10] the unrigged body is a valid static GLB", static["ok"], str(static["errors"]))
        check("[10] nothing re-rigs it", model3d.is_slider_body(path)
              and model3d._rerig_model(name, second).get("ok") is False
              and model3d.face_cleanup_state(name, second)["stored"] is False)
        check("[10] the views read current", set(v["state"] for v in base_body.base_view_states(name).values())
              == {model_overview.CURRENT}, str(base_body.base_view_states(name)))
        gone = views["left"].read_bytes()
        views["left"].unlink()
        check("[10] a missing view is due", base_body.base_refresh_plan(name, missing=True)["reason"] == "missing")
        views["left"].write_bytes(gone)
        check("[10] another skin is another body", base_body.base_signature(name, profile={
            **get_character_profile(name), "body_shape": {**get_character_profile(name)["body_shape"],
                                                          "skin": {"tone": 0.9}}}) != second)
        check("[10] bad skin values are refused", all(refused(lambda b=bad: body_shape.save(name, "sliders", skin_values=b))
              for bad in ({"tone": 2}, {"eyes": "violet"}, {"colour": 1}, {"warmth": "x"})))

        body_shape.save(name, "picture")
        artefact_graph.collect(name, explicit=True, reason="smoke")
        check("[8b] back on the picture: both bodies stay", all(f.is_file() for f in (*slider_files, *picture_files)),
              str([f.name for f in (*slider_files, *picture_files) if not f.is_file()]))
        # what was built on either body is kept, whichever way is active
        roots = artefact_graph.compute_roots(name)
        check("[10] the collector knows both bases", roots.base == picture_sig and roots.sliders is not None
              and roots.sliders.base == second)
        body_shape.save(name, "sliders")
        artefact_graph.collect(name, explicit=True, reason="smoke")
        check("[10] on the sliders: both bodies stay", all(f.is_file() for f in (*slider_files, *picture_files)))
        path.with_suffix(".json").write_text(json.dumps({**meta, "template_version": "old"}))
        check("[8] an older template is due", base_body.base_refresh_plan(name, missing=True)["reason"] == "template")
        path.with_suffix(".json").write_text(json.dumps(meta))
        body_shape.save(name, "sliders", {**meta["body_shape"]["phenotypes"], "muscle": 0.9}, {})
        check("[8] a changed value is due", base_body.base_refresh_plan(name, missing=True)["reason"] == "missing")
        check("[8b] the World Dev gate needs no route", world_dev_media.build_gate(name)[0] == [],
              str(world_dev_media.build_gate(name)))
        artefact_graph.collect(name, explicit=True, reason="smoke")
        check("[8b] the body of older values goes with its views", not any(f.is_file() for f in slider_files) and all(f.is_file() for f in picture_files))
        body_shape.save(name, "sliders", meta["body_shape"]["phenotypes"], {})
        check("[8] built again", base_body.generate_base_model(name).get("ok") is True)
        picture_head(name, check, refused)
    else:
        check("[8] stored", False)
    profile = get_character_profile(name)
    save_character_profile(name, {**profile, "age": 17})
    check("[6] the age lowered afterwards: the slider body is not shown", base_body.base_signature(name) != second
          and (model3d.find_model3d_serving(name)[0] or Path()).stem != second)
    check("[6] ... and not built", body_shape.build(name, second).get("ok") is False)
    save_character_profile(name, {**profile, "age": 30})

    bare = "Demo Bare"
    save_character_profile(bare, {"name": bare, "template": "human-default", "age": 40, "height": 180,
                                  body_shape.PROFILE_KEY: {"source": "sliders"}}, create_new=True)
    before = sorted(p.name for p in get_character_dir(bare).iterdir())
    from app.core.world_dev_media import _base_body_present
    check("[8b] the presence check creates no directory", _base_body_present(bare, get_character_profile(bare)) is False
          and sorted(p.name for p in get_character_dir(bare).iterdir()) == before)

    one_group(check, refused)
    ready_faces(check, refused)
    flanks(check)
    # [9] (a Build that the new bodies asked for ends first: a save waits for none)
    until = time.monotonic() + 600
    while figure_build.running(name) and time.monotonic() < until:
        time.sleep(0.5)
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.core.auth_dependency import require_admin
    from app.routes import figure as routes
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[require_admin] = lambda: {"role": "admin"}
    client = TestClient(app)
    prefix = next(r.path for r in routes.router.routes if r.path.endswith("/base-body/shape")).replace("{character_name}", name)
    good = client.put(prefix, json={"source": "sliders", "phenotypes": {"weight": 0.4}, "details": {"chin-width-incr": 0.3}})
    check("[9] save", good.status_code == 200 and good.json()["details"] == {"chin-width-incr": 0.3}, good.text[:200])
    toned = client.put(prefix, json={"source": "sliders", "skin": {"tone": 0.8, "eyes": "green"}})
    check("[9] the skin alone", toned.status_code == 200 and toned.json()["skin"]["eyes"] == "green"
          and toned.json()["details"] == {"chin-width-incr": 0.3}, toned.text[:200])
    check("[9] a bad age is refused", client.put(prefix, json={"source": "sliders", "phenotypes": {"age": 0.2}}).status_code == 400)
    got = client.post(prefix + "/preview", json={"phenotypes": {"weight": 0.4}, "details": {}})
    check("[9] preview bytes", got.status_code == 200 and len(got.content) == 12 * (preview.shown + 3))
    check("[9] an unknown part of the picture is refused", client.post(prefix + "/from-picture", json={"part": "tail"}).status_code == 400)
    faces = client.get(prefix + "/faces")
    check("[9] face bytes", faces.status_code == 200 and len(faces.content) == 6 * len(preview.faces)
          and 30 <= len(preview.faces) - len(preview.tris) <= 40)
    check("[9] the tab's payload", "body_shape" in base_body.base_info(name))

    from app.core import refit_pool
    refit_pool.shutdown()
    print("\nOK" if not fails else f"\n{len(fails)} FAILED: {fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
