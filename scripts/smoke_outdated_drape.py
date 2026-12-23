"""Smoke: a template drape that is due only for a new version stays on the figure until the next Build
(``garment_template.outdated_drape``, used by ``garment_assembly._wanted``).

Usage:
    ./.venv/bin/python scripts/smoke_outdated_drape.py   (no server, no Blender; a temp storage dir)

One top "TT" on the body "base", nothing under it, one picture. Derived by hand from the rule (same body, keyed parameters,
layers, pictures, shaping; only the version part of the key may differ):

[1] Its drape under today's key: ``_wanted`` grafts that one.
[2] A version goes up (``PINCH_VERSION`` + 1): ``drape_state`` says "missing" (the Build drapes it), ``_wanted`` still grafts the
    old one and leaves nothing off. On the code before (commit e3575c08a) the piece was left off.
[3] A refused drape under the new key changes nothing: "failed", the old one stays.
[4] Two old drapes: the newer one.
[5] Not only the version: other parameters, another body, another layer under it, another picture, a drape that was
    not accepted, a declined transfer, no GLB -> left off, each on its own. (Another shaping has its own rule,
    ``bust_shaping.previous_drape``: ``outdated_drape`` leaves it alone.)
[6] Textured from the cut the picture may differ (as in ``cut_stand_in``).
[7] The new drape is there: that one.
[8] Opacity, sleeve print and buttons are not in the key: changed since the drape, the version still leaves it on.
[9] The delivered figure (what the plain body wears without a built outfit model) wears it too and lists it as due;
    without any drape it is left off as before.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import paths  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="smoke_outdated_"))
paths.init(TMP / "world")
paths.init_instance(TMP / "instance")

from app.core import base_body, garment_assembly, garment_template as gt  # noqa: E402
from app.core.garment_store import write_record  # noqa: E402
from app.models import inventory  # noqa: E402

FAILS: list = []


def check(label, got, want):
    ok = got == want
    print(("OK   " if ok else "FAIL ") + label + ("" if ok else f"  got {got!r}, want {want!r}"))
    if not ok:
        FAILS.append(label)


ITEM = {"id": "TT", "name": "TT", "category": "outfit_piece", "outfit_piece": {
    "slots": ["top"], "covers": [], "partially_covers": [], "mesh_mode": "template",
    "template": {"params": {**gt.kind_defaults("top"), "kind": "top"}}}}
inventory.get_item = lambda item_id, *a, **k: ITEM if item_id == "TT" else None
base_body.current_base = lambda *a, **k: ("sig", "base")
garment_assembly.effective_mesh_items = lambda meta: ["TT"]
FOLDER = TMP / "templates"
gt.templates_dir = lambda name: FOLDER
PIC = TMP / "pic.png"
PIC.write_bytes(b"picture")
gt.texture_sources = lambda c, i: {"front": str(PIC), "back": str(PIC), "source": "cutout"}


def wanted():
    off: dict = {}
    out = garment_assembly._wanted("c", {}, bare_meta={}, left_off=off)
    return [g["fsig"] for g in out], sorted(off)


def state():
    return gt.drape_state("c", "TT", base_sha="base", lower=[])


def store(sig, stamp="2026-12-01T00:00:00", glb=True, **change):
    FOLDER.mkdir(parents=True, exist_ok=True)
    if glb:
        gt.drape_path("c", "TT", sig).write_bytes(b"glb")
    write_record(gt.drape_path("c", "TT", sig).with_suffix(".json"), {
        "item_id": "TT", "tsig": sig, "accepted": True, "params": gt.params_of(ITEM), "base_model_sha256": "base", "lower": [],
        "texture_sha": gt.texture_sha_of(gt.texture_sources("c", "TT")), "created_at": stamp, **change})


def clear():
    for p in FOLDER.rglob("*"):
        if p.is_file():
            p.unlink()


old = state()["tsig"]
store(old)
check("[1] ready", (state()["state"], wanted()), ("ready", ([old], [])))
gt.PINCH_VERSION += 1
new = state()["tsig"]
check("[2] another key", new != old, True)
check("[2] due, and still on the figure", (state()["state"], wanted()), ("missing", ([old], [])))
write_record(gt.failed_path("c", "TT", new), {"error": "stretch", "rows": [{"check": "stretch_max", "gate": True, "ok": False}]})
check("[3] refused, and still on the figure", (state()["state"], wanted()), ("failed", ([old], [])))
clear()
store("a" * 12)
store("b" * 12, "2026-12-02T00:00:00")
store("c" * 12, "2026-11-01T00:00:00")
check("[4] the newest", wanted(), (["b" * 12], []))
OTHER = {**gt.params_of(ITEM), "length_m": round(gt.params_of(ITEM)["length_m"] + 0.1, 3)}
for label, change in (("other parameters", {"params": OTHER}), ("another body", {"base_model_sha256": "other"}),
                      ("another layer under it", {"lower": ["UT"]}), ("another picture", {"texture_sha": "0" * 32}),
                      ("not accepted", {"accepted": False}),
                      ("a declined transfer", {"transfer": {"declined": True}}), ("no GLB", {"glb": False})):
    clear()
    store("a" * 12, **change)
    check(f"[5] {label}: left off", wanted(), ([], ["TT"]))
clear()
store("a" * 12, shaping={"lift": 0.5})
check("[5] another shaping: not this rule", gt.outdated_drape("c", "TT", base_sha="base", params=gt.params_of(ITEM), lower=[],
                                                              now=new), None)
clear()
ITEM["outfit_piece"]["template"]["params"]["texture"] = "cut"
store("a" * 12, texture_sha="0" * 32)
check("[6] textured from the cut", wanted(), (["a" * 12], []))
del ITEM["outfit_piece"]["template"]["params"]["texture"]
clear()
store("a" * 12, "2026-12-03T00:00:00")
store(new)
check("[7] the new drape", (state()["state"], wanted()), ("ready", ([new], [])))

# [8] another picture-only / material-only parameter keeps the key, so it must keep the old drape too
clear()
gt.PINCH_VERSION -= 1
PAR = ITEM["outfit_piece"]["template"]["params"]
for field, value in (("opacity", 0.5), ("sleeve_print", next(v for v in gt.PARAM_SPEC["sleeve_print"][1] if v != gt.params_of(ITEM)["sleeve_print"])), ("buttons", 3)):
    clear()
    before = dict(PAR)
    key_before = state()["tsig"]
    store(key_before)
    PAR[field] = value
    changed = gt.params_of(ITEM).get(field)
    check(f"[8] {field}: same key", (state()["tsig"], state()["state"]), (key_before, "ready"))
    gt.PINCH_VERSION += 1
    check(f"[8] {field} ({changed!r}): stays after a version", wanted(), ([key_before], []))
    gt.PINCH_VERSION -= 1
    PAR.clear()
    PAR.update(before)

# [9] the delivered figure (what the plain body wears while no outfit model is built) agrees with the assembly
from app.core import figure  # noqa: E402

clear()
store(state()["tsig"])
SETS = figure.WornSets(in_body=(), off_pipeline=(), hair_in_body=False, hair_item="", pieces={"top": "TT"}, own={"TT": "clothing"}, template=("TT",))
WANT = figure.Figure(signature="s", bsig="sig", shape="sig", texture="", in_body=(), own=("TT",), template=("TT",),
                     pieces={"top": "TT"})
figure._wanted = lambda *a, **k: (WANT, SETS, "")
figure.texture_key = lambda *a, **k: ""
base_body.base_model_sha256 = lambda *a, **k: "base"


def fig():
    return figure._delivered("c", profile={}, items=[])[1]


def rows(f):
    return [(r["wanted"], r["delivered"], r["note"]) for r in figure._pending("c", WANT, f, {}) if r["key"] == "TT"]


check("[9] ready: worn, nothing due", (fig().own, fig().due_drapes(), rows(fig())), (("TT",), (), []))
gt.PINCH_VERSION += 1
check("[9] new version: worn, not left off", (fig().own, fig().left_out), (("TT",), {}))
check("[9] and listed as due", rows(fig()), [("template", figure.OUTDATED_DRAPE, gt.OUTDATED)])
clear()
check("[9] no drape at all: left off", (fig().own, fig().left_out, rows(fig())),
      ((), {"TT": gt.NOT_DRAPED}, [("template", figure.LEFT_OUT, gt.NOT_DRAPED)]))

print("FAIL" if FAILS else "PASS", len(FAILS), "failed")
sys.exit(1 if FAILS else 0)
