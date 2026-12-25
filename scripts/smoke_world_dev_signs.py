#!/usr/bin/env python3
"""Smoke: create_sign / update_sign of World Dev (Paket 5, stage 1), media OFF.

Usage:
    ./.venv/bin/python -m scripts.smoke_world_dev_signs

A temp world, no server, no LLM, no Blender; every call goes through
world_dev.registry.run_tool as the agent loop calls it.

WHERE THE EXPECTED VALUES COME FROM
-----------------------------------
(a) create_sign HOTEL [3, 0.9] with broken [3] and one more colour set -> one
    prop, two variants, usable mesh at once; the line names the wall distance
    0.12 / 2 = 0.06 m. find_props and map_region name text, form and colour.
(b) Refusals write nothing: unknown key, 25 characters, no size.
(c) Six signs do not use up create_prop's limit of 6: a create_prop after
    them is accepted.
(d) update_sign text MOTEL goes to both variants, the placement keeps its id;
    colours without variant are refused (2 variants); a light set by hand
    survives a text change; the same values again -> "nothing to change".
(e) Undo of turn 2 -> HOTEL again in both variants, with the light from
    before; undo of turn 1 -> no sign prop left.
(f) Foreign change: after the run's update somebody else sets another text ->
    the undo skips the sign and leaves that text.
(g) read_manual{signs} < 16 000 characters and names every form and glyph.
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
TMP = Path(tempfile.mkdtemp(prefix="smoke_wd_signs_"))
os.environ["ANIMATION_CLIPS_DIR"] = str(TMP / "clips")
from app.core import paths  # noqa: E402

paths.init(TMP)
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()
from app.core import props, sign_font, sign_mesh, sign_props  # noqa: E402
from app.core import world_dev_runs as wr  # noqa: E402
from app.core import world_dev_tools  # noqa: E402,F401 — registers the tools
from app.core.world_dev import read as wt_read, registry as wt  # noqa: E402
from app.core import world_dev_undo as wu  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


def call(rid, turn, tool, args):
    return wt.run_tool(wt.ToolCtx(run_id=rid, turn=turn), tool, args)


def sign_ids():
    return [p["id"] for p in props.list_props(read_only=True) if "sign" in (p.get("tags") or [])]


HOTEL = {"name": "Hotel sign", "text": "HOTEL", "size_m": [3, .9], "colors": ["#ff2fa8"], "broken": [3],
         "flicker": "neon", "variants": [{"colors": ["#20e0ff"]}]}
run = wr.create_run("signs", "m", "p", "u", 60, 300000, media_enabled=False)
print("(a) create")
res = call(run, 1, "create_sign", HOTEL)
check("created", res.ok, res.line)
pid = (sign_ids() or [""])[0]
check("two variants with both tiers", props.variant_count(pid) == 2
      and all(set(props.model_gallery(pid, i).tiers()) >= {"full", "low"} for i in (0, 1)))
check("wall distance 0.06", "0.06 m in front" in res.line, res.line)
line = call(run, 1, "find_props", {"query": "hotel"}).line
check("find_props names it", all(s in line for s in ('"HOTEL"', "sign band", "#ff2fa8", "v1 #20e0ff", "broken 3"))
      and "no mesh yet" not in line, line)
put = call(run, 1, "place_world_prop", {"prop_id": pid, "x": 5, "z": 5.06, "offset_y": 3, "variant": 1})
check("placed", put.ok, put.line)
line = call(run, 1, "map_region", {"min_x": 0, "min_z": 0, "max_x": 10, "max_z": 10}).line
check("map_region shows the placed variant", '"HOTEL"' in line and "#20e0ff" in line, line)

print("(b) refusals")
for bad, needle in (({**HOTEL, "font": "x"}, "font"), ({**HOTEL, "text": "A" * 25}, "25"),
                    ({"name": "X", "text": "A"}, "size_m")):
    res = call(run, 1, "create_sign", bad)
    check(f"refused: {needle}", not res.ok and needle in res.line, res.line)
check("nothing written", len(sign_ids()) == 1, sign_ids())

print("(c) limits")
for i in range(6):
    call(run, 1, "create_sign", {"name": f"S{i}", "text": str(i), "size_m": [1, 1], "colors": ["#ffffff"]})
res = call(run, 1, "create_prop", {"name": "Crate", "category": "outdoor", "width_m": 1, "depth_m": 1,
                                   "height_m": 1, "mount": "floor", "description": "a wooden crate"})
check("7 signs leave create_prop its own limit", res.ok and len(sign_ids()) == 7, res.line)

print("(d) update")
hand = {**props.variant_light(pid, 1), "intensity": 1.0}
props.set_variant_light(pid, 1, hand)
res = call(run, 2, "update_sign", {"prop_id": pid, "text": "MOTEL"})
check("both variants", res.ok and [s["text"] for s in sign_props.signs(pid)] == ["MOTEL", "MOTEL"], res.line)
check("the hand-set light stays", props.variant_light(pid, 1)["intensity"] == 1.0
      and props.variant_light(pid, 0)["intensity"] == 4.5, props.variant_light(pid, 1))
res = call(run, 2, "update_sign", {"prop_id": pid, "colors": ["#ffffff"]})
check("colours need the variant", not res.ok and "variant" in res.line, res.line)
check("nothing to change", "nothing to change" in call(run, 2, "update_sign", {"prop_id": pid, "text": "MOTEL"}).line)
check("no sign refused", not call(run, 2, "update_sign", {"prop_id": "nope", "text": "A"}).ok)

print("(e) undo")
report = wu.undo(run, turn=2)
check("turn 2 undone", [s["text"] for s in sign_props.signs(pid)] == ["HOTEL", "HOTEL"]
      and props.variant_light(pid, 1)["intensity"] == 1.0, report)
report = wu.undo(run)
check("run undone, no sign left", not sign_ids(), (report, sign_ids()))

print("(f) foreign change")
wr.set_status(run, "rolled_back")
run2 = wr.create_run("signs 2", "m", "p", "u", 60, 300000, media_enabled=False)
own = sign_props.create("Bar", [sign_props.check_spec({"text": "BAR"})])
bar = sign_ids()[0]
call(run2, 1, "update_sign", {"prop_id": bar, "text": "PUB"})
sign_props.store(bar, 0, sign_props.check_spec({"text": "INN"}))
report = wu.undo(run2)
check("left alone", sign_props.signs(bar)[0]["text"] == "INN", report)

print("(g) manual")
text = wt_read.render_manual("signs")
check("below 16 000 characters", len(text) < 16000, len(text))
absent = [w for w in (*sign_mesh.FORMS, *sign_font.GLYPHS, *sign_props.FLICKERS) if f"`{w}`" not in text]
check("names every form, glyph and flicker", not absent, absent)

print("smoke_world_dev_signs:", "PASS" if not failures else f"FAIL {failures}")
sys.exit(bool(failures))
